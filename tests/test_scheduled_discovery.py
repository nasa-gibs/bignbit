"""Tests for scheduled discovery of granules in CMR"""
# pylint: disable=redefined-outer-name
import hashlib
import json
from datetime import datetime, timezone
from unittest import mock

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import bignbit.utils
from bignbit import scheduled_discovery
from bignbit.scheduled_discovery import (CollectionNotFound, TooManyGranules, UnsupportedCollection, commit_handler,
                                         compute_window, discover_handler, execution_name, resolve_settings)
from bignbit.workflow_message import build_workflow_input

REGION = 'us-west-2'
STATE_TABLE = 'test-scheduled-discovery'
MANIFEST_BUCKET = 'test-internal'
MANIFEST_PREFIX = 'bignbit-scheduled-discovery'
CONFIG_BUCKET = 'test-config'
STACK = 'test-stack'
COLLECTION_ID = 'oscar-nrt'
SHORT_NAME = 'OSCAR_L4_OC_NRT_V2.0'
COLLECTION_CONCEPT_ID = 'C2102958977-POCLOUD'
SCHEDULED_TIME = '2026-12-05T08:23:00Z'
OSCAR = {'short_name': SHORT_NAME, 'version': '2.0', 'provider': 'POCLOUD'}
SETTINGS = resolve_settings(OSCAR)
NOW = datetime(2026, 12, 5, 8, 23, tzinfo=timezone.utc)


def granule(number, revision=1):
    """A CMR UMM-JSON search result item for an OSCAR granule"""
    return {
        'meta': {'concept-id': f'G{number}-POCLOUD', 'provider-id': 'POCLOUD', 'revision-id': revision},
        'umm': {'GranuleUR': f'oscar_currents_nrt_{number}'}
    }


def collection(concept_id, short_name=SHORT_NAME, version='2.0'):
    """A CMR UMM-JSON collection search result item"""
    return {'meta': {'concept-id': concept_id}, 'umm': {'ShortName': short_name, 'Version': version}}


class FakeResponse:
    """Just enough of requests.Response"""

    def __init__(self, body, headers=None):
        self.body = body
        self.headers = headers or {}

    def json(self):
        """The response body"""
        return self.body

    def raise_for_status(self):
        """Successful responses only"""


class FakeCmr:
    """
    A fake CMR session. ``pages`` are the granule search result pages; every page but the last gets a
    CMR-Search-After header. Each request is recorded in ``calls`` as (url, params, headers).
    """

    def __init__(self, pages=None, hits=None, collections=None):
        self.pages = pages if pages is not None else [[granule(1), granule(2, revision=3)]]
        self.hits = hits if hits is not None else sum(len(page) for page in self.pages)
        self.collections = collections if collections is not None else [collection(COLLECTION_CONCEPT_ID)]
        self.calls = []
        self.next_pages = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, url, params=None, headers=None, timeout=None):
        """Answer a collection or granule search"""
        assert timeout > 0
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if '/collections.umm_json' in url:
            return FakeResponse({'items': self.collections})

        search_after = (headers or {}).get('CMR-Search-After')
        page_number = self.next_pages[search_after] if search_after else 0
        headers = {'CMR-Hits': str(self.hits)}
        if page_number < len(self.pages) - 1:
            headers['CMR-Search-After'] = f'["after-page-{page_number}"]'
            self.next_pages[headers['CMR-Search-After']] = page_number + 1
        return FakeResponse({'items': self.pages[page_number]}, headers)

    @property
    def granule_calls(self):
        """The granule search requests"""
        return [call for call in self.calls if '/granules.umm_json' in call[0]]


@pytest.fixture
def aws(monkeypatch):
    """Mocked AWS with the state table, the manifest and config buckets, OSCAR's dataset configuration and the
    environment the Lambda functions are deployed with"""
    for name, value in {'AWS_ACCESS_KEY_ID': 'testing', 'AWS_SECRET_ACCESS_KEY': 'testing', 'AWS_SESSION_TOKEN': 'testing',
                        'AWS_DEFAULT_REGION': REGION, 'CMR_ENVIRONMENT': 'ops', 'STATE_TABLE': STATE_TABLE,
                        'MANIFEST_BUCKET': MANIFEST_BUCKET, 'MANIFEST_PREFIX': MANIFEST_PREFIX, 'STACK': STACK,
                        'CONFIG_BUCKET': CONFIG_BUCKET, 'CONFIG_DIR': 'big-config'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('AWS_PROFILE', raising=False)
    monkeypatch.setattr(bignbit.utils, 'AWS_ACCOUNT_ID', None)

    with mock_aws():
        boto3.client('dynamodb').create_table(
            TableName=STATE_TABLE, BillingMode='PAY_PER_REQUEST',
            KeySchema=[{'AttributeName': 'collection_id', 'KeyType': 'HASH'}],
            AttributeDefinitions=[{'AttributeName': 'collection_id', 'AttributeType': 'S'}])
        s3 = boto3.client('s3')
        for bucket in (MANIFEST_BUCKET, CONFIG_BUCKET):
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={'LocationConstraint': REGION})
        put_config({'sendToHarmony': True, 'imgVariables': [{'id': 'all'}]})
        yield s3


@pytest.fixture
def cmr(monkeypatch):
    """Replace the CMR session with a fake, recording the CMR environment of each session in ``environments``"""
    fake = FakeCmr()
    fake.environments = []

    def open_session(cmr_env):
        fake.environments.append(cmr_env)
        return fake
    monkeypatch.setattr(scheduled_discovery, 'open_cmr_session', open_session)
    return fake


@pytest.fixture
def sfn(aws):  # pylint: disable=unused-argument
    """A Step Functions state machine whose executions can hold a lease"""
    client = boto3.client('stepfunctions')
    arn = client.create_state_machine(
        name='test-ScheduledDiscovery', roleArn='arn:aws:iam::123456789012:role/step',
        definition=json.dumps({'StartAt': 'Done', 'States': {'Done': {'Type': 'Succeed'}}}))['stateMachineArn']
    client.state_machine_arn = arn
    return client


def put_config(config):
    """Store OSCAR's dataset configuration"""
    boto3.client('s3').put_object(Bucket=CONFIG_BUCKET, Key=f'big-config/{SHORT_NAME}.cfg', Body=json.dumps(config))


def execution_arn(name='run-1'):
    """ARN of a discovery execution"""
    return f'arn:aws:states:{REGION}:123456789012:execution:test-ScheduledDiscovery:{name}'


def state_item():
    """The collection's item in the state table"""
    return boto3.resource('dynamodb').Table(STATE_TABLE).get_item(Key={'collection_id': COLLECTION_ID}).get('Item')


def put_state(**attributes):
    """Write the collection's item in the state table"""
    boto3.resource('dynamodb').Table(STATE_TABLE).put_item(Item={'collection_id': COLLECTION_ID, **attributes})


def discover(arn=None, **request):
    """Run the discover handler for OSCAR as the schedule would, with request fields added or replaced"""
    request = {'collection_id': COLLECTION_ID, 'collection': dict(OSCAR), 'scheduled_time': SCHEDULED_TIME, **request}
    return discover_handler({'execution_arn': arn or execution_arn(), 'request': request}, None)


def commit(arn=None, **event):
    """Run the commit handler for OSCAR, with event fields added or replaced"""
    event = {'collection_id': COLLECTION_ID, 'execution_arn': arn or execution_arn(), 'window_end': '2026-12-05T08:13:00Z',
             'count': 2, 'commit_checkpoint': True, **event}
    return commit_handler(event, None)


# Settings

def test_settings_defaults():
    """Settings that are missing or null get their defaults; the rest are kept"""
    settings = resolve_settings({**OSCAR, 'collection_concept_id': None, 'max_concurrency': 5})

    assert settings == {**OSCAR, 'search_field': 'revision_date', 'created_within_days': 30, 'initial_lookback_minutes': 1440,
                        'overlap_minutes': 60, 'settle_minutes': 10, 'max_catchup_hours': 72, 'max_granules_per_run': 2000,
                        'max_concurrency': 5}


@pytest.mark.parametrize('settings, message', [({**OSCAR, 'search_field': 'updated_at'}, 'search_field must be one of'),
                                               ({'version': '2.0'}, 'short_name'),
                                               ({**OSCAR, 'cmr_environment': 'SIT'}, 'cmr_environment must be one of')])
def test_settings_rejected(settings, message):
    """Only revision_date, created_at and temporal searches and the UAT and OPS CMR environments are supported, and a
    short name is required"""
    with pytest.raises(ValueError, match=message):
        resolve_settings(settings)


# Window

def test_window_first_run():
    """The first run looks back initial_lookback_minutes from settle_minutes before now"""
    assert compute_window(SETTINGS, NOW, None) == {'start': '2026-12-04T08:13:00Z', 'end': '2026-12-05T08:13:00Z', 'clamped': False}


def test_window_overlaps_checkpoint():
    """Later runs start overlap_minutes before the checkpoint"""
    window = compute_window(SETTINGS, NOW, '2026-12-04T08:13:00Z')

    assert window == {'start': '2026-12-04T07:13:00Z', 'end': '2026-12-05T08:13:00Z', 'clamped': False}


def test_window_clamped_after_long_outage(caplog):
    """After an outage the window starts no earlier than max_catchup_hours before its end, with a warning"""
    window = compute_window(SETTINGS, NOW, '2026-11-20T08:13:00Z')

    assert window == {'start': '2026-12-02T08:13:00Z', 'end': '2026-12-05T08:13:00Z', 'clamped': True}
    assert 'max_catchup_hours' in caplog.text


def test_window_explicit():
    """An explicit window replaces the computed one and is not clamped"""
    window = compute_window(SETTINGS, NOW, '2026-12-04T08:13:00Z', {'start': '2026-10-01T00:00:00Z', 'end': '2026-11-01T00:00:00Z'})

    assert window == {'start': '2026-10-01T00:00:00Z', 'end': '2026-11-01T00:00:00Z', 'clamped': False}


@pytest.mark.parametrize('checkpoint, explicit_window', [
    (None, {'start': '2026-11-01T00:00:00Z', 'end': '2026-10-01T00:00:00Z'}),
    ('2026-12-05T10:00:00Z', None)
])
def test_window_must_end_after_it_starts(checkpoint, explicit_window):
    """A window that does not end after it starts, such as one starting from a checkpoint in the future, is an error"""
    with pytest.raises(ValueError, match='must end after it starts'):
        compute_window(SETTINGS, NOW, checkpoint, explicit_window)


# Execution names

@pytest.mark.parametrize('search_field, rerun_tag, name', [
    ('revision_date', None, 'sched-G1-POCLOUD-r7'),
    ('created_at', None, 'sched-G1-POCLOUD'),
    ('revision_date', 'cmap2', 'sched-G1-POCLOUD-r7-cmap2'),
    ('created_at', 'cmap2', 'sched-G1-POCLOUD-cmap2'),
    ('revision_date', 'cmap 2/v1.1', 'sched-G1-POCLOUD-r7-cmap_2_v1_1'),
    ('temporal', None, 'sched-G1-POCLOUD-r7')
])
def test_execution_name(search_field, rerun_tag, name):
    """Each revision gets its own name unless searching by creation date, and temporal backfills share the names of
    revision date searches; the rerun tag is appended and sanitised"""
    assert execution_name(granule(1, revision=7), search_field, rerun_tag) == name


def test_execution_name_truncated():
    """Names over 80 characters are truncated and end with the first 8 hex characters of their SHA-256 hash"""
    full_name = 'sched-G1-POCLOUD-r7-' + 'x' * 70

    name = execution_name(granule(1, revision=7), 'revision_date', 'x' * 70)

    assert len(name) == 80
    assert name == full_name[:71] + '-' + hashlib.sha256(full_name.encode()).hexdigest()[:8]
    assert name != execution_name(granule(1, revision=7), 'revision_date', 'x' * 69 + 'y')


# CMR searches

def test_search_by_revision_date(aws, cmr):
    """Revision date searches also require the granule to have been created within created_within_days"""
    discover()

    url, params, headers = cmr.granule_calls[0]
    assert url == 'https://cmr.earthdata.nasa.gov/search/granules.umm_json'
    assert params == {'collection_concept_id': COLLECTION_CONCEPT_ID, 'revision_date[]': '2026-12-04T08:13:00Z,2026-12-05T08:13:00Z',
                      'created_at[]': '2026-11-05T08:23:00Z,', 'page_size': 2000}
    assert headers == {}


def test_search_by_created_at(aws, cmr):
    """Created at searches use only the created_at range"""
    discover(collection={**OSCAR, 'search_field': 'created_at', 'created_within_days': 1})

    _, params, _ = cmr.granule_calls[0]
    assert params == {'collection_concept_id': COLLECTION_CONCEPT_ID, 'created_at[]': '2026-12-04T08:13:00Z,2026-12-05T08:13:00Z',
                      'page_size': 2000}


def test_scheduled_searches_never_temporal(aws, cmr):
    """Revision date and created at searches do not use temporal"""
    discover()
    discover(execution_arn('run-2'), collection={**OSCAR, 'search_field': 'created_at'})

    assert not [call for call in cmr.calls if 'temporal' in json.dumps(call)]


def test_search_pages_with_search_after(aws, cmr):
    """Pages are requested with the CMR-Search-After header of the previous page until a page comes without one"""
    cmr.pages = [[granule(1)], [granule(2)], [granule(3)]]
    cmr.hits = 3

    result = discover()

    assert [headers for _, _, headers in cmr.granule_calls] == [{}, {'CMR-Search-After': '["after-page-0"]'},
                                                                 {'CMR-Search-After': '["after-page-1"]'}]
    assert result['count'] == 3


def test_search_stops_at_empty_page(aws, cmr):
    """An empty page ends the search even with a CMR-Search-After header"""
    cmr.pages = [[granule(1)], [], [granule(3)]]

    assert discover()['count'] == 1
    assert len(cmr.granule_calls) == 2


def test_collection_lookup(aws, cmr):
    """Without a configured concept id the collection is looked up by short name, version and provider"""
    discover()

    url, params, _ = cmr.calls[0]
    assert url == 'https://cmr.earthdata.nasa.gov/search/collections.umm_json'
    assert params == {'short_name': SHORT_NAME, 'version': '2.0', 'provider': 'POCLOUD'}
    assert cmr.granule_calls[0][1]['collection_concept_id'] == COLLECTION_CONCEPT_ID


def test_configured_concept_id_is_verified(aws, cmr):
    """A configured collection concept id is checked in CMR before searching its granules"""
    cmr.collections = [collection('C1-POCLOUD')]

    discover(collection={**OSCAR, 'collection_concept_id': 'C1-POCLOUD'})

    url, params, _ = cmr.calls[0]
    assert url == 'https://cmr.earthdata.nasa.gov/search/collections.umm_json'
    assert params == {'concept_id': 'C1-POCLOUD'}
    assert cmr.granule_calls[0][1]['collection_concept_id'] == 'C1-POCLOUD'


def test_configured_concept_id_missing(aws, cmr):
    """A configured concept id that CMR does not have, such as one from the other CMR environment, fails the run
    instead of finding nothing"""
    cmr.collections = []

    with pytest.raises(CollectionNotFound, match='found 0 .*another CMR environment'):
        discover(collection={**OSCAR, 'collection_concept_id': 'C2102958977-POCLOUD'})

    assert not cmr.granule_calls
    assert 'lease_owner' not in state_item()


def test_configured_concept_id_of_another_collection(aws, cmr):
    """A configured concept id that belongs to another collection fails the run"""
    cmr.collections = [collection('C1-POCLOUD', 'MUR-JPL-L4-GLOB-v4.1', '4.1')]

    with pytest.raises(CollectionNotFound, match=f'is MUR-JPL-L4-GLOB-v4.1 version 4.1, not {SHORT_NAME} version 2.0'):
        discover(collection={**OSCAR, 'collection_concept_id': 'C1-POCLOUD'})

    assert not cmr.granule_calls


@pytest.mark.parametrize('count', [0, 2])
def test_collection_lookup_requires_one_match(aws, cmr, count):
    """No matching collection, or more than one, fails the run and releases the lease"""
    cmr.collections = [collection(COLLECTION_CONCEPT_ID)] * count

    with pytest.raises(CollectionNotFound, match=f'found {count}'):
        discover()
    assert 'lease_owner' not in state_item()


def test_stack_cmr_environment_by_default(aws, cmr):
    """Without a cmr_environment setting the collection is discovered in the stack's CMR environment"""
    result = discover()

    assert cmr.environments == ['OPS']
    manifest = json.loads(aws.get_object(Bucket=MANIFEST_BUCKET, Key=result['manifest']['key'])['Body'].read())
    assert {entry['input']['meta']['cmr']['cmrEnvironment'] for entry in manifest} == {'OPS'}


def test_collection_cmr_environment(aws, cmr, caplog):
    """A collection's cmr_environment replaces the stack's for the search and for the browse image workflow, which
    uses the message's CMR environment for CMR and Harmony"""
    caplog.set_level('INFO', logger='scheduled_discovery')

    result = discover(collection={**OSCAR, 'cmr_environment': 'uat'})

    assert cmr.environments == ['UAT']
    assert {url.split('/search/')[0] for url, _, _ in cmr.calls} == {'https://cmr.uat.earthdata.nasa.gov'}
    manifest = json.loads(aws.get_object(Bucket=MANIFEST_BUCKET, Key=result['manifest']['key'])['Body'].read())
    assert manifest[0]['input'] == build_workflow_input(granule(1), SHORT_NAME, '2.0', 'UAT', STACK)
    assert '"cmr_environment": "UAT"' in caplog.text


def test_cmr_session_sends_token(monkeypatch):
    """The CMR session sends an Earthdata Login token for the CMR environment as a bearer token"""
    monkeypatch.setattr(bignbit.utils, 'get_edl_creds', lambda: ('user', 'pass'))
    get_token = mock.Mock(return_value='token')
    monkeypatch.setattr(bignbit.utils, 'get_cmr_user_token', get_token)

    with scheduled_discovery.open_cmr_session('OPS') as session:
        assert session.headers['Authorization'] == 'Bearer token'
    get_token.assert_called_once_with('user', 'pass', 'OPS')


# Manifest and result

def test_manifest(aws, cmr):
    """The manifest names one workflow execution per granule revision and is written under the execution's name"""
    result = discover()

    key = f'{MANIFEST_PREFIX}/{COLLECTION_ID}/run-1/manifest.json'
    assert result == {
        'skipped': False,
        'count': 2,
        'window': {'start': '2026-12-04T08:13:00Z', 'end': '2026-12-05T08:13:00Z', 'clamped': False},
        'manifest': {'bucket': MANIFEST_BUCKET, 'key': key},
        'max_concurrency': 10,
        'commit_checkpoint': True
    }
    manifest = json.loads(aws.get_object(Bucket=MANIFEST_BUCKET, Key=key)['Body'].read())
    assert manifest == [
        {'name': 'sched-G1-POCLOUD-r1', 'input': build_workflow_input(granule(1), SHORT_NAME, '2.0', 'OPS', STACK)},
        {'name': 'sched-G2-POCLOUD-r3', 'input': build_workflow_input(granule(2, revision=3), SHORT_NAME, '2.0', 'OPS', STACK)}
    ]


def test_manual_run(aws, cmr):
    """A manual run can give a window, skip committing the checkpoint and tag execution names"""
    result = discover(scheduled_time=None, window={'start': '2026-10-01T00:00:00Z', 'end': '2026-10-02T00:00:00Z'},
                      commit_checkpoint=False, rerun_tag='cmap2')

    assert result['window'] == {'start': '2026-10-01T00:00:00Z', 'end': '2026-10-02T00:00:00Z', 'clamped': False}
    assert result['commit_checkpoint'] is False
    manifest = json.loads(aws.get_object(Bucket=MANIFEST_BUCKET, Key=result['manifest']['key'])['Body'].read())
    assert [entry['name'] for entry in manifest] == ['sched-G1-POCLOUD-r1-cmap2', 'sched-G2-POCLOUD-r3-cmap2']


def test_commit_checkpoint_must_be_boolean(aws, cmr):
    """A commit_checkpoint that is not true or false is rejected before taking the lease"""
    with pytest.raises(ValueError, match='commit_checkpoint'):
        discover(commit_checkpoint='false')
    assert state_item() is None


def test_discovery_logs_one_json_line(aws, cmr, caplog):
    """The run is summarised in one JSON log line"""
    caplog.set_level('INFO', logger='scheduled_discovery')

    discover()

    summaries = [json.loads(record.message) for record in caplog.records if record.message.startswith('{')]
    assert summaries == [{'collection_id': COLLECTION_ID, 'cmr_environment': 'OPS', 'collection_concept_id': COLLECTION_CONCEPT_ID,
                          'search_field': 'revision_date', 'granules_discovered': 2,
                          'window': {'start': '2026-12-04T08:13:00Z', 'end': '2026-12-05T08:13:00Z', 'clamped': False}}]


# Temporal backfills

NOVEMBER_1_TO_8 = {'start': '2026-11-01T00:00:00Z', 'end': '2026-11-08T00:00:00Z'}


def test_temporal_backfill(aws, cmr):
    """A manual run can search by data date. It has no created_at floor, does not move the checkpoint unless asked,
    and names executions by revision like revision date searches"""
    result = discover(collection={**OSCAR, 'search_field': 'temporal'}, scheduled_time=None, window=NOVEMBER_1_TO_8)

    _, params, _ = cmr.granule_calls[0]
    assert params == {'collection_concept_id': COLLECTION_CONCEPT_ID, 'temporal[]': '2026-11-01T00:00:00Z,2026-11-08T00:00:00Z',
                      'page_size': 2000}
    assert result['commit_checkpoint'] is False
    assert result['window'] == {**NOVEMBER_1_TO_8, 'clamped': False}
    manifest = json.loads(aws.get_object(Bucket=MANIFEST_BUCKET, Key=result['manifest']['key'])['Body'].read())
    assert [entry['name'] for entry in manifest] == ['sched-G1-POCLOUD-r1', 'sched-G2-POCLOUD-r3']


def test_temporal_backfill_leaves_checkpoint(aws, cmr):
    """Committing a temporal backfill only releases the lease, whatever the data dates of its window"""
    put_state(checkpoint='2026-12-04T08:13:00Z')
    result = discover(collection={**OSCAR, 'search_field': 'temporal'},
                      window={'start': '2026-12-01T00:00:00Z', 'end': '2026-12-31T00:00:00Z'})

    assert commit(window_end=result['window']['end'], commit_checkpoint=result['commit_checkpoint']) == {'checkpoint_moved': False}
    assert state_item()['checkpoint'] == '2026-12-04T08:13:00Z'
    assert 'lease_owner' not in state_item()


@pytest.mark.parametrize('request_fields, message', [
    ({}, 'needs an explicit window'),
    ({'window': NOVEMBER_1_TO_8, 'commit_checkpoint': True}, 'can not move the checkpoint')
])
def test_temporal_rejected(aws, cmr, request_fields, message):
    """A temporal search needs an explicit window and can not move the checkpoint; it is rejected before taking the
    lease"""
    with pytest.raises(ValueError, match=message):
        discover(collection={**OSCAR, 'search_field': 'temporal'}, **request_fields)

    assert state_item() is None
    assert not cmr.calls


# Lease

def test_lease_taken_and_window_from_checkpoint(aws, cmr):
    """The run takes the lease and starts its window overlap_minutes before the checkpoint"""
    put_state(checkpoint='2026-12-04T20:00:00Z')

    result = discover()

    assert result['window']['start'] == '2026-12-04T19:00:00Z'
    assert state_item()['lease_owner'] == execution_arn()


def test_skip_while_owner_running(aws, cmr, sfn):
    """A run is skipped while the execution holding the lease is still running, and the lease is left alone"""
    owner = sfn.start_execution(stateMachineArn=sfn.state_machine_arn, name='run-0')['executionArn']
    put_state(lease_owner=owner, checkpoint='2026-12-04T08:13:00Z')

    result = discover()

    assert result == {'skipped': True, 'count': 0, 'window': {'start': None, 'end': None, 'clamped': False},
                      'manifest': {'bucket': None, 'key': None}, 'max_concurrency': 10, 'commit_checkpoint': True}
    assert state_item()['lease_owner'] == owner
    assert not cmr.calls


@pytest.mark.parametrize('stopped', [True, False])
def test_take_over_from_dead_owner(aws, cmr, sfn, stopped):
    """A lease held by an execution that has stopped, or no longer exists, is taken over"""
    owner = sfn.start_execution(stateMachineArn=sfn.state_machine_arn, name='run-0')['executionArn']
    if stopped:
        sfn.stop_execution(executionArn=owner)
    else:
        owner = owner.replace('run-0', 'gone')
    put_state(lease_owner=owner)

    assert discover()['skipped'] is False
    assert state_item()['lease_owner'] == execution_arn()


def test_retry_keeps_own_lease(aws, cmr):
    """A retried discovery step finds the lease held by its own execution and carries on"""
    put_state(lease_owner=execution_arn())

    assert discover()['skipped'] is False


def test_skip_when_another_run_takes_the_lease_first():
    """Losing the race to take the lease skips the run"""
    table = mock.Mock()
    table.get_item.return_value = {}
    table.update_item.side_effect = ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'UpdateItem')

    assert scheduled_discovery.acquire_lease(table, mock.Mock(), COLLECTION_ID, execution_arn()) is None


def test_too_many_granules(aws, cmr):
    """More hits than max_granules_per_run fails the run before anything is written, and releases the lease"""
    cmr.hits = 101

    with pytest.raises(TooManyGranules, match='101'):
        discover(collection={**OSCAR, 'max_granules_per_run': 100})

    assert 'lease_owner' not in state_item()
    assert 'checkpoint' not in state_item()
    assert aws.list_objects_v2(Bucket=MANIFEST_BUCKET)['KeyCount'] == 0


def test_unsupported_collection(aws, cmr):
    """A collection not sent to Harmony is refused and the lease released"""
    put_config({'sendToHarmony': False, 'imageFilenameRegex': '.*png'})

    with pytest.raises(UnsupportedCollection):
        discover()

    assert 'lease_owner' not in state_item()
    assert not cmr.calls


# Commit

def test_commit_moves_checkpoint(aws):
    """Committing moves the checkpoint to the end of the window, records the run and releases the lease"""
    put_state(lease_owner=execution_arn(), checkpoint='2026-12-04T08:13:00Z')

    assert commit() == {'checkpoint_moved': True}

    item = state_item()
    assert item['checkpoint'] == item['last_window_end'] == '2026-12-05T08:13:00Z'
    assert item['last_count'] == 2
    assert 'last_run' in item
    assert 'lease_owner' not in item


def test_first_commit_sets_checkpoint(aws):
    """A collection without a checkpoint gets one"""
    put_state(lease_owner=execution_arn())

    assert commit() == {'checkpoint_moved': True}
    assert state_item()['checkpoint'] == '2026-12-05T08:13:00Z'


@pytest.mark.parametrize('window_end', ['2026-12-05T08:13:00Z', '2026-12-01T00:00:00Z'])
def test_commit_never_rewinds_checkpoint(aws, window_end):
    """A window ending at or before the checkpoint leaves it alone, but still releases the lease"""
    put_state(lease_owner=execution_arn(), checkpoint='2026-12-05T08:13:00Z')

    assert commit(window_end=window_end) == {'checkpoint_moved': False}

    assert state_item()['checkpoint'] == '2026-12-05T08:13:00Z'
    assert 'lease_owner' not in state_item()


@pytest.mark.parametrize('event', [{'commit_checkpoint': False}, {'window_end': None}])
def test_commit_only_releases_lease(aws, event):
    """Without commit_checkpoint or a window end the lease is released and the checkpoint left alone"""
    put_state(lease_owner=execution_arn(), checkpoint='2026-12-04T08:13:00Z')

    assert commit(**event) == {'checkpoint_moved': False}

    assert state_item()['checkpoint'] == '2026-12-04T08:13:00Z'
    assert 'lease_owner' not in state_item()


def test_commit_without_lease(aws, caplog):
    """An execution that does not hold the lease moves nothing, releases nothing and does not fail"""
    put_state(lease_owner=execution_arn('other'), checkpoint='2026-12-04T08:13:00Z')

    assert commit() == {'checkpoint_moved': False}

    assert state_item()['lease_owner'] == execution_arn('other')
    assert state_item()['checkpoint'] == '2026-12-04T08:13:00Z'
    assert 'nothing to release' in caplog.text


def test_discover_then_commit(aws, cmr):
    """A scheduled run followed by its commit leaves the checkpoint at the end of its window and the lease free"""
    result = discover()
    commit(window_end=result['window']['end'], count=result['count'], commit_checkpoint=result['commit_checkpoint'])

    item = state_item()
    assert item['checkpoint'] == '2026-12-05T08:13:00Z'
    assert 'lease_owner' not in item
