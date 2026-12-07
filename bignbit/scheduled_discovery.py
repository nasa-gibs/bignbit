"""
Scheduled discovery: searches CMR on a schedule for new or revised granules of a collection and starts the browse
image workflow once per granule revision.

Two plain Lambda handlers (not CMA tasks) back the discovery state machine defined in
terraform/scheduled_discovery_definition.tpl:

- ``discover_handler`` takes the collection's lease, works out the search window from its checkpoint, searches CMR
  and writes the manifest of browse image workflow executions that the state machine's Distributed Map starts
- ``commit_handler`` moves the collection's checkpoint to the end of the window and releases the lease

Each collection's state (checkpoint and lease) is one item, keyed by ``collection_id``, in a DynamoDB table.
"""
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

import boto3
import requests
from botocore.exceptions import ClientError

from bignbit.workflow_message import build_workflow_input, cmr_host

LOGGER = logging.getLogger('scheduled_discovery')

TIME_FORMAT = '%Y-%m-%dT%H:%M:%SZ'
# Searching by temporal (the granule's data dates) is only allowed for manual runs with an explicit window
TEMPORAL = 'temporal'
SEARCH_FIELDS = ('revision_date', 'created_at', TEMPORAL)
CMR_ENVIRONMENTS = ('UAT', 'OPS')
DEFAULT_SETTINGS = {
    'search_field': 'revision_date',
    'created_within_days': 30,
    'initial_lookback_minutes': 1440,
    'overlap_minutes': 60,
    'settle_minutes': 10,
    'max_catchup_hours': 72,
    'max_granules_per_run': 2000,
    'max_concurrency': 10
}
CMR_PAGE_SIZE = 2000
CMR_TIMEOUT_SECONDS = 60
MAX_EXECUTION_NAME_LENGTH = 80
EXECUTION_NAME_HASH_LENGTH = 8
CONDITIONAL_CHECK_FAILED = 'ConditionalCheckFailedException'


class UnsupportedCollection(Exception):
    """
    Exception for a collection whose dataset configuration does not send it to Harmony
    """


class TooManyGranules(Exception):
    """
    Exception for a discovery window holding more granules than the collection's max_granules_per_run
    """


class CollectionNotFound(Exception):
    """
    Exception for a collection that does not resolve to exactly one CMR collection
    """


def _set_log_level():
    """Set the log level from the LOGGING_LEVEL environment variable, as the other handlers do."""
    levels = {
        'critical': logging.CRITICAL, 'error': logging.ERROR,
        'warn': logging.WARNING, 'warning': logging.WARNING,
        'info': logging.INFO, 'debug': logging.DEBUG
    }
    LOGGER.setLevel(levels.get(os.environ.get('LOGGING_LEVEL', 'info'), logging.INFO))


def format_time(value: datetime) -> str:
    """Format a time in UTC as YYYY-MM-DDTHH:MM:SSZ."""
    return value.astimezone(timezone.utc).strftime(TIME_FORMAT)


def parse_time(value: str) -> datetime:
    """Parse an ISO 8601 time such as 2026-12-05T08:23:00Z; a time without an offset is taken to be UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _error_code(error: ClientError) -> str:
    """Return the error code of a botocore ClientError."""
    return error.response.get('Error', {}).get('Code', '')


def resolve_settings(collection: dict) -> dict:
    """
    Apply the defaults to a collection's discovery settings and validate them

    Parameters
    ----------
    collection: dict
      The collection's settings from the schedule or a manual run. Settings that are missing or null get their default.

    Returns
    -------
    dict
      The settings with every default applied

    Raises
    ------
    ValueError
      If the short name is missing, the search field is not revision_date, created_at or temporal, or the CMR
      environment is not UAT or OPS
    """
    settings = dict(DEFAULT_SETTINGS)
    settings.update({key: value for key, value in collection.items() if value is not None})

    if not settings.get('short_name'):
        raise ValueError('The collection settings must include short_name')
    if settings['search_field'] not in SEARCH_FIELDS:
        raise ValueError(f"search_field must be one of {', '.join(SEARCH_FIELDS)}, not {settings['search_field']!r}")
    if 'cmr_environment' in settings:
        settings['cmr_environment'] = str(settings['cmr_environment']).upper()
        if settings['cmr_environment'] not in CMR_ENVIRONMENTS:
            raise ValueError(f"cmr_environment must be one of {', '.join(CMR_ENVIRONMENTS)}, not {settings['cmr_environment']!r}")
    return settings


def resolve_commit_checkpoint(request: dict, search_field: str) -> bool:
    """
    Decide whether the run moves the collection's checkpoint

    Runs move it unless ``commit_checkpoint`` is false. A temporal search, a manual backfill by data date, never does:
    its window is made of data dates while the checkpoint is a revision or creation time. It also needs an explicit
    window, since there is no checkpoint of data dates to start from.

    Parameters
    ----------
    request: dict
      The request the discovery execution was started with
    search_field: str
      The collection's search field

    Returns
    -------
    bool
      Whether to move the checkpoint at the end of the run

    Raises
    ------
    ValueError
      If commit_checkpoint is not true or false, or a temporal search has no window or asks to move the checkpoint
    """
    temporal = search_field == TEMPORAL
    commit_checkpoint = request.get('commit_checkpoint', not temporal)
    if not isinstance(commit_checkpoint, bool):
        raise ValueError(f'commit_checkpoint must be true or false, not {commit_checkpoint!r}')
    if temporal and not request.get('window'):
        raise ValueError('A temporal search is only for manual runs and needs an explicit window of data dates')
    if temporal and commit_checkpoint:
        raise ValueError('A temporal search can not move the checkpoint; leave commit_checkpoint out or set it to false')
    return commit_checkpoint


def compute_window(settings: dict, now: datetime, checkpoint: str | None, explicit_window: dict | None = None) -> dict:
    """
    Work out the time window to search CMR in

    The window ends ``settle_minutes`` before now and starts ``overlap_minutes`` before the checkpoint, or
    ``initial_lookback_minutes`` before its end on a collection's first run. It is never longer than
    ``max_catchup_hours``. An explicit window replaces all of this.

    Parameters
    ----------
    settings: dict
      The collection's settings, from ``resolve_settings``
    now: datetime
      The time the run is for: the schedule's time, or the current time
    checkpoint: str | None
      End of the last window that was committed, or None if there is none
    explicit_window: dict | None
      ``start`` and ``end`` given for a manual run

    Returns
    -------
    dict
      ``start`` and ``end`` formatted as YYYY-MM-DDTHH:MM:SSZ, and ``clamped``: whether the start was moved forward
      to respect max_catchup_hours

    Raises
    ------
    ValueError
      If the window does not end after it starts
    """
    clamped = False
    if explicit_window:
        start = parse_time(explicit_window['start'])
        end = parse_time(explicit_window['end'])
    else:
        end = now - timedelta(minutes=settings['settle_minutes'])
        if checkpoint:
            start = parse_time(checkpoint) - timedelta(minutes=settings['overlap_minutes'])
        else:
            start = end - timedelta(minutes=settings['initial_lookback_minutes'])

        earliest = end - timedelta(hours=settings['max_catchup_hours'])
        if start < earliest:
            LOGGER.warning('Window start %s is more than max_catchup_hours (%s) before its end %s; starting at %s '
                           'instead. Granules revised in between are not discovered unless backfilled.',
                           format_time(start), settings['max_catchup_hours'], format_time(end), format_time(earliest))
            start = earliest
            clamped = True

    if start >= end:
        raise ValueError(f'The discovery window must end after it starts: {format_time(start)} to {format_time(end)}')
    return {'start': format_time(start), 'end': format_time(end), 'clamped': clamped}


def execution_name(granule_item: dict, search_field: str, rerun_tag: str | None = None) -> str:
    """
    Name the browse image workflow execution for a granule

    The name is ``sched-<concept id>``, followed by ``-r<revision id>`` unless searching by creation date so that each
    revision is imaged once, and by ``-<rerun_tag>`` when given. A temporal backfill uses the same names as revision
    date searches, so it does not start a revision they already imaged. Characters Step Functions does not allow are
    replaced with ``_``, and a name longer than 80 characters is truncated and ends with part of its SHA-256 hash.

    Parameters
    ----------
    granule_item: dict
      The granule's CMR search result item in UMM-JSON format
    search_field: str
      revision_date, created_at or temporal
    rerun_tag: str | None
      Tag that gives a reprocessing run new execution names

    Returns
    -------
    str
      The execution name
    """
    meta = granule_item['meta']
    name = f"sched-{meta['concept-id']}"
    if search_field != 'created_at':
        name += f"-r{meta['revision-id']}"
    if rerun_tag:
        name += f'-{rerun_tag}'

    name = re.sub(r'[^A-Za-z0-9_-]', '_', name)
    if len(name) > MAX_EXECUTION_NAME_LENGTH:
        digest = hashlib.sha256(name.encode('utf-8')).hexdigest()[:EXECUTION_NAME_HASH_LENGTH]
        name = f'{name[:MAX_EXECUTION_NAME_LENGTH - EXECUTION_NAME_HASH_LENGTH - 1]}-{digest}'
    return name


def _execution_is_running(sfn_client, execution_arn: str) -> bool:
    """True if the Step Functions execution exists and is running."""
    try:
        return sfn_client.describe_execution(executionArn=execution_arn)['status'] == 'RUNNING'
    except sfn_client.exceptions.ExecutionDoesNotExist:
        return False


def acquire_lease(table, sfn_client, collection_id: str, execution_arn: str) -> dict | None:
    """
    Take the collection's lease for an execution, so that only one discovery run per collection is in progress

    A lease held by an execution that is no longer running is taken over.

    Parameters
    ----------
    table
      The DynamoDB table holding the state of each collection
    sfn_client
      Step Functions client, used to check whether the execution holding the lease is still running
    collection_id: str
      The collection's key in the table
    execution_arn: str
      ARN of the discovery execution taking the lease

    Returns
    -------
    dict | None
      The collection's state as it was before the lease was taken (empty on its first run), or None if another
      execution holds the lease and is still running, or took it first
    """
    key = {'collection_id': collection_id}
    state = table.get_item(Key=key, ConsistentRead=True).get('Item', {})
    owner = state.get('lease_owner')

    if owner and owner != execution_arn and _execution_is_running(sfn_client, owner):
        LOGGER.info('Skipping discovery for %s: execution %s holds the lease and is still running', collection_id, owner)
        return None

    if owner:
        LOGGER.info('Taking over the lease for %s from execution %s, which is not running', collection_id, owner)
        condition, values = 'lease_owner = :old', {':old': owner}
    else:
        condition, values = 'attribute_not_exists(lease_owner)', {}

    try:
        table.update_item(
            Key=key,
            UpdateExpression='SET lease_owner = :me, lease_acquired = :now',
            ConditionExpression=condition,
            ExpressionAttributeValues={':me': execution_arn, ':now': format_time(datetime.now(timezone.utc)), **values}
        )
    except ClientError as ex:
        if _error_code(ex) != CONDITIONAL_CHECK_FAILED:
            raise
        LOGGER.info('Skipping discovery for %s: another execution took the lease first', collection_id)
        return None
    return state


def release_lease(table, collection_id: str, execution_arn: str) -> bool:
    """
    Release the collection's lease without moving its checkpoint

    Returns
    -------
    bool
      True if the lease was released; False if the execution did not hold it, which is logged rather than raised
    """
    try:
        table.update_item(
            Key={'collection_id': collection_id},
            UpdateExpression='REMOVE lease_owner, lease_acquired',
            ConditionExpression='lease_owner = :me',
            ExpressionAttributeValues={':me': execution_arn}
        )
    except ClientError as ex:
        if _error_code(ex) != CONDITIONAL_CHECK_FAILED:
            raise
        LOGGER.warning('Lease for %s is not held by %s; nothing to release', collection_id, execution_arn)
        return False
    return True


def check_collection_supported(short_name: str):
    """
    Raise UnsupportedCollection unless the collection's dataset configuration sends it to Harmony

    Discovery only supports Harmony collections; the workflow's other branch expects files staged by Cumulus.
    """
    from bignbit.get_dataset_configuration import get_collection_config  # pylint: disable=import-outside-toplevel

    config_key = f"{os.environ['CONFIG_DIR']}/{short_name}.cfg"
    config = get_collection_config(os.environ['CONFIG_BUCKET'], config_key)
    if config.get('sendToHarmony') is not True:
        raise UnsupportedCollection(f'Scheduled discovery only supports collections sent to Harmony, but {config_key} '
                                    f'does not set sendToHarmony to true')


def open_cmr_session(cmr_env: str) -> requests.Session:
    """Return a requests session that sends an Earthdata Login token to CMR as a bearer token."""
    from bignbit import utils  # pylint: disable=import-outside-toplevel

    edl_user, edl_pass = utils.get_edl_creds()
    token = utils.get_cmr_user_token(edl_user, edl_pass, cmr_env)
    session = requests.Session()
    session.headers['Authorization'] = f'Bearer {token}'
    return session


def get_collection_concept_id(session: requests.Session, cmr_env: str, settings: dict) -> str:
    """
    Return the collection's concept id, checking that the collection exists in CMR

    A configured ``collection_concept_id`` must exist in the CMR environment and belong to the configured short name
    and version, so that a concept id from the other environment, or of another collection, fails the run instead of
    finding nothing. Without one, the collection is looked up by short name, version and provider.

    Raises
    ------
    CollectionNotFound
      If CMR does not find exactly one collection, or the configured concept id belongs to another collection
    """
    configured_id = settings.get('collection_concept_id')
    if configured_id:
        params = {'concept_id': configured_id}
    else:
        params = {name: settings.get(name) for name in ('short_name', 'version', 'provider') if settings.get(name)}
    response = session.get(f'https://{cmr_host(cmr_env)}/search/collections.umm_json', params=params,
                           timeout=CMR_TIMEOUT_SECONDS)
    response.raise_for_status()

    items = response.json().get('items', [])
    if len(items) != 1:
        hint = ' (is it a concept id from another CMR environment?)' if configured_id else ''
        raise CollectionNotFound(f'Expected 1 collection in CMR {cmr_env} matching {params}, found {len(items)}{hint}')

    umm = items[0].get('umm', {})
    found = (umm.get('ShortName'), umm.get('Version'))
    expected = (settings['short_name'], settings.get('version') or found[1])
    if configured_id and found != expected:
        raise CollectionNotFound(f'Collection {configured_id} in CMR {cmr_env} is {found[0]} version {found[1]}, '
                                 f'not {expected[0]} version {expected[1]}')
    return items[0]['meta']['concept-id']


def search_granules(session: requests.Session, cmr_env: str, collection_concept_id: str, settings: dict, window: dict,
                    now: datetime) -> list[dict]:
    """
    Find the collection's granules whose search field falls in the window

    ``revision_date`` and ``created_at`` match the time CMR last revised or first created the granule; CMR only
    matches a granule's latest revision. ``temporal`` matches granules whose data dates overlap the window. When
    searching by revision date, granules CMR first created more than ``created_within_days`` before now are left out,
    so that a bulk update of old granules is not re-imaged. Results are paged with CMR-Search-After.

    Returns
    -------
    list[dict]
      The granules' CMR search result items in UMM-JSON format

    Raises
    ------
    TooManyGranules
      If CMR reports more hits than ``max_granules_per_run``
    """
    search_field = settings['search_field']
    params = {
        'collection_concept_id': collection_concept_id,
        f'{search_field}[]': f"{window['start']},{window['end']}",
        'page_size': CMR_PAGE_SIZE
    }
    if search_field == 'revision_date':
        created_after = now - timedelta(days=settings['created_within_days'])
        params['created_at[]'] = f'{format_time(created_after)},'

    url = f'https://{cmr_host(cmr_env)}/search/granules.umm_json'
    granules = []
    headers = {}
    while True:
        response = session.get(url, params=params, headers=headers, timeout=CMR_TIMEOUT_SECONDS)
        response.raise_for_status()

        first_page = not headers
        if first_page:
            hits = int(response.headers.get('CMR-Hits', 0))
            if hits > settings['max_granules_per_run']:
                raise TooManyGranules(f'CMR found {hits} granules of {collection_concept_id} between {window["start"]} and '
                                      f'{window["end"]}, more than max_granules_per_run ({settings["max_granules_per_run"]})')

        page = response.json().get('items', [])
        granules.extend(page)
        search_after = response.headers.get('CMR-Search-After')
        if not page or not search_after:
            return granules
        headers = {'CMR-Search-After': search_after}


def write_manifest(entries: list[dict], collection_id: str, execution_arn: str) -> dict:
    """
    Write the manifest the Distributed Map reads to ``<MANIFEST_PREFIX>/<collection_id>/<execution name>/manifest.json``

    Returns
    -------
    dict
      The manifest's ``bucket`` and ``key``
    """
    from bignbit import utils  # pylint: disable=import-outside-toplevel

    bucket = os.environ['MANIFEST_BUCKET']
    key = f"{os.environ['MANIFEST_PREFIX']}/{collection_id}/{execution_arn.rsplit(':', 1)[-1]}/manifest.json"
    utils.upload_string_as_object(bucket, key, json.dumps(entries))
    return {'bucket': bucket, 'key': key}


def discover_handler(event, _context):
    """
    Find a collection's new or revised granules and write the manifest of workflow executions to start for them

    Parameters
    ----------
    event: dict
      ``execution_arn`` of the discovery execution and the ``request`` it was started with: ``collection_id`` and
      ``collection`` settings, plus optionally ``scheduled_time`` (sent by the schedule), and ``window``,
      ``commit_checkpoint`` and ``rerun_tag`` for manual runs. Manual runs may also set the collection's
      ``search_field`` to ``temporal`` to search by data date. A collection's ``cmr_environment`` replaces the
      stack's CMR_ENVIRONMENT.

    Returns
    -------
    dict
      ``skipped``, ``count``, ``window`` (``start``, ``end``, ``clamped``), ``manifest`` (``bucket``, ``key``),
      ``max_concurrency`` and ``commit_checkpoint``. Every key is present even when the run is skipped.
    """
    _set_log_level()
    execution_arn = event['execution_arn']
    request = event['request']
    collection_id = request['collection_id']
    settings = resolve_settings(request['collection'])
    commit_checkpoint = resolve_commit_checkpoint(request, settings['search_field'])
    now = parse_time(request['scheduled_time']) if request.get('scheduled_time') else datetime.now(timezone.utc)
    # The collection's own CMR environment, or the stack's. The browse image workflow uses it for CMR and Harmony.
    cmr_env = settings.get('cmr_environment') or os.environ['CMR_ENVIRONMENT'].upper()

    result = {
        'skipped': True,
        'count': 0,
        'window': {'start': None, 'end': None, 'clamped': False},
        'manifest': {'bucket': None, 'key': None},
        'max_concurrency': settings['max_concurrency'],
        'commit_checkpoint': commit_checkpoint
    }

    table = boto3.resource('dynamodb').Table(os.environ['STATE_TABLE'])
    state = acquire_lease(table, boto3.client('stepfunctions'), collection_id, execution_arn)
    if state is None:
        return result

    try:
        check_collection_supported(settings['short_name'])
        window = compute_window(settings, now, state.get('checkpoint'), request.get('window'))

        with open_cmr_session(cmr_env) as session:
            concept_id = get_collection_concept_id(session, cmr_env, settings)
            granules = search_granules(session, cmr_env, concept_id, settings, window, now)

        entries = [
            {
                'name': execution_name(granule, settings['search_field'], request.get('rerun_tag')),
                'input': build_workflow_input(granule, settings['short_name'], settings.get('version'), cmr_env,
                                              os.environ['STACK'])
            }
            for granule in granules
        ]
        manifest = write_manifest(entries, collection_id, execution_arn)
    except Exception:
        release_lease(table, collection_id, execution_arn)
        raise

    LOGGER.info(json.dumps({'collection_id': collection_id, 'cmr_environment': cmr_env, 'collection_concept_id': concept_id,
                            'search_field': settings['search_field'], 'granules_discovered': len(entries), 'window': window}))
    result.update(skipped=False, count=len(entries), window=window, manifest=manifest)
    return result


def commit_handler(event, _context):
    """
    Move the collection's checkpoint to the end of the window and release the lease

    The checkpoint only moves when ``commit_checkpoint`` is true and ``window_end`` is set, and never backwards. In
    every other case, or if the execution no longer holds the lease, the lease is only released.

    Parameters
    ----------
    event: dict
      ``collection_id``, ``execution_arn``, ``window_end``, ``count`` and ``commit_checkpoint``

    Returns
    -------
    dict
      ``checkpoint_moved``: whether the checkpoint was moved
    """
    _set_log_level()
    collection_id = event['collection_id']
    execution_arn = event['execution_arn']
    window_end = event.get('window_end')
    table = boto3.resource('dynamodb').Table(os.environ['STATE_TABLE'])

    if event.get('commit_checkpoint') and window_end:
        try:
            table.update_item(
                Key={'collection_id': collection_id},
                UpdateExpression='SET checkpoint = :end, last_window_end = :end, last_count = :count, last_run = :now '
                                 'REMOVE lease_owner, lease_acquired',
                ConditionExpression='lease_owner = :me AND (attribute_not_exists(checkpoint) OR checkpoint < :end)',
                ExpressionAttributeValues={
                    ':end': window_end,
                    ':count': event.get('count') or 0,
                    ':now': format_time(datetime.now(timezone.utc)),
                    ':me': execution_arn
                }
            )
            LOGGER.info('Moved the checkpoint for %s to %s', collection_id, window_end)
            return {'checkpoint_moved': True}
        except ClientError as ex:
            if _error_code(ex) != CONDITIONAL_CHECK_FAILED:
                raise
            LOGGER.warning('Not moving the checkpoint for %s to %s: either %s does not hold the lease or the '
                           'checkpoint is already at or after it', collection_id, window_end, execution_arn)

    release_lease(table, collection_id, execution_arn)
    return {'checkpoint_moved': False}
