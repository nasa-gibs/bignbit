"""Tests for the scheduled discovery state machine definition template"""
import json
import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parent.parent / 'terraform' / 'scheduled_discovery_definition.tpl'
VARIABLES = {
    'DiscoverGranulesLambda': 'arn:aws:lambda:us-west-2:123456789012:function:test-bignbit-discover_granules',
    'CommitCheckpointLambda': 'arn:aws:lambda:us-west-2:123456789012:function:test-bignbit-commit_discovery_checkpoint',
    'BrowseImageWorkflowArn': 'arn:aws:states:us-west-2:123456789012:stateMachine:test-BrowseImageWorkflow',
    'ManifestBucket': 'test-internal',
    'ManifestPrefix': 'bignbit-scheduled-discovery'
}


def render(variables: dict) -> str:
    """Substitute ${Name} template variables the way Terraform's templatefile does"""
    return re.sub(r'\$\{(\w+)\}', lambda match: variables[match.group(1)], TEMPLATE.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def definition():
    """The rendered definition"""
    return json.loads(render(VARIABLES))


def state_scopes(scope):
    """Yield every set of states: the top level, then the states of each Map's ItemProcessor"""
    yield scope
    for state in scope['States'].values():
        if 'ItemProcessor' in state:
            yield from state_scopes(state['ItemProcessor'])


def test_uses_exactly_the_template_variables():
    """Every template variable is one Terraform passes, and every one passed is used"""
    used = set(re.findall(r'\$\{(\w+)\}', TEMPLATE.read_text(encoding='utf-8')))

    assert used == set(VARIABLES)


def test_transitions_exist(definition):
    """StartAt and every Next, Default and Catch target names a state in the same scope"""
    scopes = list(state_scopes(definition))
    assert len(scopes) == 2

    for scope in scopes:
        states = scope['States']
        targets = [scope['StartAt']]
        for state in states.values():
            targets += [state[key] for key in ('Next', 'Default') if key in state]
            targets += [choice['Next'] for choice in state.get('Choices', [])]
            targets += [catch['Next'] for catch in state.get('Catch', [])]
        assert set(targets) <= set(states), set(targets) - set(states)


def test_every_state_ends_or_moves_on(definition):
    """Each state either transitions, ends or is terminal"""
    for scope in state_scopes(definition):
        for name, state in scope['States'].items():
            assert state['Type'] in ('Succeed', 'Fail', 'Choice') or 'Next' in state or state.get('End') is True, name


def test_map_starts_browse_image_workflow(definition):
    """The Distributed Map reads the manifest and starts each browse image workflow execution by name"""
    run = definition['States']['Run Browse Image Workflows']
    task = run['ItemProcessor']['States']['Run Browse Image Workflow']

    assert run['ItemProcessor']['ProcessorConfig'] == {'Mode': 'DISTRIBUTED', 'ExecutionType': 'STANDARD'}
    assert run['ItemReader']['Parameters'] == {'Bucket.$': '$.discovery.manifest.bucket', 'Key.$': '$.discovery.manifest.key'}
    assert run['MaxConcurrencyPath'] == '$.discovery.max_concurrency'
    assert run['ToleratedFailurePercentage'] == 100
    assert run['ResultWriter']['Parameters'] == {'Bucket': 'test-internal', 'Prefix': 'bignbit-scheduled-discovery/map-results'}
    assert task['Resource'] == 'arn:aws:states:::states:startExecution.sync:2'
    assert task['Parameters'] == {'StateMachineArn': VARIABLES['BrowseImageWorkflowArn'], 'Name.$': '$.name', 'Input.$': '$.input'}


def test_discovery_result_has_every_key(definition):
    """The discovery step keeps all six keys the handler returns"""
    selector = definition['States']['Discover Granules']['ResultSelector']

    assert selector == {f'{key}.$': f'$.Payload.{key}'
                        for key in ('skipped', 'count', 'window', 'manifest', 'max_concurrency', 'commit_checkpoint')}


def test_failures_release_the_lease(definition):
    """Failures in discovery or the map release the lease without committing, then fail the execution"""
    states = definition['States']
    release = states['Release Lease']

    for name in ('Discover Granules', 'Run Browse Image Workflows'):
        assert states[name]['Catch'] == [{'ErrorEquals': ['States.ALL'], 'ResultPath': '$.error', 'Next': 'Release Lease'}]
    assert release['Parameters']['Payload']['commit_checkpoint'] is False
    assert release['ResultPath'] is None
    assert states[release['Next']] == {**states[release['Next']], 'Type': 'Fail', 'Error': 'ScheduledDiscoveryFailed'}
