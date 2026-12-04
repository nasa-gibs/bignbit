"""Tests for the browse image workflow input message builder"""
import copy

import pytest

from bignbit.workflow_message import build_workflow_input, cmr_host

GRANULE_ITEM = {
    'meta': {'concept-id': 'G3330000001-POCLOUD', 'provider-id': 'POCLOUD', 'revision-id': 4,
             'revision-date': '2026-12-04T09:15:00.000Z'},
    'umm': {'GranuleUR': 'oscar_currents_nrt_20261201', 'CollectionReference': {'ShortName': 'OSCAR_L4_OC_NRT_V2.0', 'Version': '2.0'}}
}


def test_message_shape():
    """The message is the minimal Cumulus message the browse image workflow expects"""
    message = build_workflow_input(GRANULE_ITEM, 'OSCAR_L4_OC_NRT_V2.0', '2.0', 'ops', 'podaac-ops-svc')

    assert message == {
        'cumulus_meta': {},
        'meta': {
            'buckets': {},
            'cmr': {'clientId': 'bignbit', 'cmrEnvironment': 'OPS', 'provider': 'POCLOUD'},
            'collection': {'name': 'OSCAR_L4_OC_NRT_V2.0', 'version': '2.0'},
            'stack': 'podaac-ops-svc',
            'provider': {}
        },
        'payload': {
            'granules': [
                {
                    'granuleId': 'oscar_currents_nrt_20261201',
                    'provider': 'POCLOUD',
                    'cmrLink': 'https://cmr.earthdata.nasa.gov/search/concepts/G3330000001-POCLOUD.umm_json',
                    'cmrConceptId': 'G3330000001-POCLOUD'
                }
            ]
        }
    }


def test_same_granule_gives_identical_message():
    """Nothing run specific goes into the message, so starting an execution for it stays idempotent"""
    first = build_workflow_input(GRANULE_ITEM, 'OSCAR_L4_OC_NRT_V2.0', '2.0', 'UAT', 'stack', client_id='client')
    second = build_workflow_input(copy.deepcopy(GRANULE_ITEM), 'OSCAR_L4_OC_NRT_V2.0', '2.0', 'UAT', 'stack', client_id='client')

    assert first == second
    assert 'revision' not in str(first) and '2026-12-04' not in str(first)


def test_version_omitted_when_none():
    """A collection without a version gets only its name"""
    message = build_workflow_input(GRANULE_ITEM, 'OSCAR_L4_OC_NRT_V2.0', None, 'UAT', 'stack')

    assert message['meta']['collection'] == {'name': 'OSCAR_L4_OC_NRT_V2.0'}


@pytest.mark.parametrize('cmr_env, host', [('UAT', 'cmr.uat.earthdata.nasa.gov'), ('uat', 'cmr.uat.earthdata.nasa.gov'),
                                           ('OPS', 'cmr.earthdata.nasa.gov')])
def test_cmr_host(cmr_env, host):
    """UAT and OPS map to their CMR hosts whatever the case"""
    assert cmr_host(cmr_env) == host


def test_unknown_cmr_environment():
    """Only UAT and OPS are CMR environments"""
    with pytest.raises(ValueError, match='Unknown CMR environment'):
        build_workflow_input(GRANULE_ITEM, 'OSCAR_L4_OC_NRT_V2.0', '2.0', 'SIT', 'stack')
