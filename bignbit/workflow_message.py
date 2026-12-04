"""
Builds the Cumulus-style input message that starts the browse image workflow for a granule, without Cumulus
"""
CMR_HOSTS = {
    'UAT': 'cmr.uat.earthdata.nasa.gov',
    'OPS': 'cmr.earthdata.nasa.gov'
}


def cmr_host(cmr_env: str) -> str:
    """
    Return the CMR hostname for a CMR environment

    Parameters
    ----------
    cmr_env: str
      CMR environment, UAT or OPS (case insensitive)

    Returns
    -------
    str
      The hostname, e.g. cmr.earthdata.nasa.gov

    Raises
    ------
    ValueError
      If the environment is not UAT or OPS
    """
    try:
        return CMR_HOSTS[cmr_env.upper()]
    except KeyError as ex:
        raise ValueError(f'Unknown CMR environment {cmr_env!r}') from ex


def build_workflow_input(granule_item: dict, collection_name: str, collection_version: str | None, cmr_env: str,
                         stack: str, client_id: str = 'bignbit') -> dict:
    """
    Build the input message for one execution of the browse image workflow.

    The message contains nothing specific to the run that builds it, so the same granule always gives the same
    message and starting an execution for it with the same name is idempotent.

    Parameters
    ----------
    granule_item: dict
      The granule's CMR search result item in UMM-JSON format (``meta`` and ``umm``)
    collection_name: str
      Collection short name; the workflow loads the dataset configuration named after it
    collection_version: str | None
      Collection version, left out of the message when None
    cmr_env: str
      CMR environment the granule was found in, UAT or OPS
    stack: str
      Value for ``meta.stack``
    client_id: str
      CMR client id

    Returns
    -------
    dict
      A Cumulus message with the granule as the only item in ``payload.granules``
    """
    meta = granule_item['meta']
    concept_id = meta['concept-id']
    provider = meta['provider-id']
    cmr_env = cmr_env.upper()

    collection = {'name': collection_name}
    if collection_version is not None:
        collection['version'] = collection_version

    return {
        'cumulus_meta': {},
        'meta': {
            'buckets': {},
            'cmr': {
                'clientId': client_id,
                'cmrEnvironment': cmr_env,
                'provider': provider
            },
            'collection': collection,
            'stack': stack,
            'provider': {}
        },
        'payload': {
            'granules': [
                {
                    'granuleId': granule_item['umm']['GranuleUR'],
                    'provider': provider,
                    'cmrLink': f'https://{cmr_host(cmr_env)}/search/concepts/{concept_id}.umm_json',
                    'cmrConceptId': concept_id
                }
            ]
        }
    }
