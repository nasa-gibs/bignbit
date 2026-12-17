"""Unit tests for submit_harmony_job module"""
import datetime
import json
import pathlib
from unittest.mock import Mock, patch

import pytest
from harmony import Collection, Dimension, Request

from bignbit.submit_harmony_job import (
    DEFAULT_SCALE_EXTENT_POLAR,
    granule_intersects_scale_extent,
    submit_harmony_job,
    generate_harmony_request,
)

# UMM-G of NISAR_L2_GCOV_BETA_V1 granule
# NISAR_L2_PR_GCOV_023_165_D_132_4005_SHSH_A_20260625T161727_20260625T161803_P05023_N_F_J_001 (UAT), whose
# GPolygon lies near the south pole
NISAR_SOUTH_POLE_UMM_G = json.loads(
    pathlib.Path(__file__).parent.joinpath('data', 'nisar_gcov_south_pole_umm_g.json').read_text(encoding='utf-8'))


def _umm_geometry(**geometry):
    """Build a minimal UMM-G record with the given HorizontalSpatialDomain Geometry"""
    return {'SpatialExtent': {'HorizontalSpatialDomain': {'Geometry': geometry}}}


def _bounding_rectangle(west, south, east, north):
    """Build a minimal UMM-G record with a single bounding rectangle"""
    return _umm_geometry(BoundingRectangles=[{
        'WestBoundingCoordinate': west,
        'SouthBoundingCoordinate': south,
        'EastBoundingCoordinate': east,
        'NorthBoundingCoordinate': north,
    }])


def _umm_points(points):
    """Convert (longitude, latitude) tuples to UMM-G points"""
    return [{'Longitude': lon, 'Latitude': lat} for lon, lat in points]


# Bounding rectangle over northern England
ENGLAND_UMM_G = _bounding_rectangle(-1.5764115398911676, 53.16576937966237, 0.13775556312331405, 54.1833287538677)


class TestSubmitHarmonyJob:
    """Test cases for submit_harmony_job function"""

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    @patch('bignbit.submit_harmony_job.generate_harmony_request')
    @patch('bignbit.submit_harmony_job.datetime')
    def test_submit_harmony_job_success(self, mock_datetime, mock_generate_request, mock_get_client):
        """Test successful harmony job submission"""
        mock_now = datetime.datetime(2023, 5, 15, 10, 30, 0, tzinfo=datetime.timezone.utc)
        mock_datetime.datetime.now.return_value = mock_now
        mock_datetime.timezone.utc = datetime.timezone.utc

        mock_client = Mock()
        mock_job = Mock()
        mock_job.job_id = 'test-job-123'
        mock_client.submit.return_value = mock_job
        mock_client.request_as_url.return_value = 'https://harmony.earthdata.nasa.gov/test-url'
        mock_get_client.return_value = mock_client

        mock_request = Mock()
        mock_generate_request.return_value = mock_request

        cmr_env = 'UAT'
        collection_concept_id = 'C1234567890-POCLOUD'
        collection_name = 'TEST_COLLECTION'
        granule_concept_id = 'G1234567890-POCLOUD'
        granule_id = 'test_granule_001'
        variable = 'test_variable'
        output_width = '1024'
        output_height = '512'
        output_crs = 'EPSG:4326'
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'format': 'image/png',
                'outputCrs': ['EPSG:4326']
            }
        }
        bignbit_staging_bucket = 'podaac-sit-svc-internal'
        harmony_staging_path = 'harmony-output'

        result = submit_harmony_job(
            cmr_env, collection_concept_id, collection_name, granule_concept_id,
            granule_id, variable, output_width, output_height, output_crs, big_config,
            bignbit_staging_bucket, harmony_staging_path
        )

        expected_destination_url = 's3://podaac-sit-svc-internal/harmony-output/test_collection/20230515'
        mock_generate_request.assert_called_once_with(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, expected_destination_url
        )
        mock_get_client.assert_called_once_with(cmr_env)
        mock_client.submit.assert_called_once_with(mock_request)

        assert result == {
            'job': mock_job,
            'granule_id': granule_id,
            'granule_concept_id': granule_concept_id,
            'variable': variable,
            'output_crs': output_crs
        }

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    @patch('bignbit.submit_harmony_job.generate_harmony_request')
    @patch('bignbit.submit_harmony_job.datetime')
    def test_submit_harmony_job_with_different_collection_name_casing(self, mock_datetime, mock_generate_request, mock_get_client):
        """Test that collection name is properly lowercased in destination URL"""
        # Arrange
        mock_now = datetime.datetime(2023, 12, 25, 15, 45, 30, tzinfo=datetime.timezone.utc)
        mock_datetime.datetime.now.return_value = mock_now
        mock_datetime.timezone.utc = datetime.timezone.utc

        mock_client = Mock()
        mock_job = Mock()
        mock_client.submit.return_value = mock_job
        mock_client.request_as_url.return_value = 'https://harmony.earthdata.nasa.gov/test-url'
        mock_get_client.return_value = mock_client

        mock_request = Mock()
        mock_generate_request.return_value = mock_request

        collection_name = 'MIXED_Case_Collection_NAME'

        submit_harmony_job(
            'OPS', 'C1234567890-POCLOUD', collection_name, 'G1234567890-POCLOUD',
            'test_granule', 'var1', '1024', '512', 'EPSG:4326', {'config': {'format': 'image/png'}},
            'bucket', 'path'
        )

        expected_destination_url = 's3://bucket/path/mixed_case_collection_name/20231225'
        mock_generate_request.assert_called_once()
        args, kwargs = mock_generate_request.call_args
        assert args[7] == expected_destination_url

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_client_error(self, mock_get_client):
        """Test handling of harmony client errors"""
        mock_client = Mock()
        mock_client.submit.side_effect = Exception("Harmony service unavailable")
        mock_get_client.return_value = mock_client

        with pytest.raises(Exception, match="Harmony service unavailable"):
            submit_harmony_job(
                'UAT', 'C1234567890-POCLOUD', 'test_collection', 'G1234567890-POCLOUD',
                'test_granule', 'variable', '1024', '512', 'EPSG:4326', {'config': {'format': 'image/png'}},
                'bucket', 'path'
            )

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_skips_granule_outside_scale_extent(self, mock_get_client):
        """Test that no job is submitted when the granule lies outside of the polar scale extent"""
        result = submit_harmony_job(
            'UAT', 'C1234567890-ASF', 'NISAR_L2_GCOV_BETA_V1', 'G1283005027-ASF',
            'test_granule', 'HHHH', 1024, 1024, 'EPSG:3413', {'config': {'format': 'image/png'}},
            'bucket', 'path', granule_umm_json=NISAR_SOUTH_POLE_UMM_G
        )

        assert result is None
        mock_get_client.assert_not_called()

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_submits_granule_inside_scale_extent(self, mock_get_client):
        """Test that a job is submitted when the granule lies inside the polar scale extent"""
        mock_client = Mock()
        mock_get_client.return_value = mock_client

        result = submit_harmony_job(
            'UAT', 'C1234567890-ASF', 'NISAR_L2_GCOV_BETA_V1', 'G1283005027-ASF',
            'test_granule', 'HHHH', 1024, 1024, 'EPSG:3031', {'config': {'format': 'image/png'}},
            'bucket', 'path', granule_umm_json=NISAR_SOUTH_POLE_UMM_G
        )

        mock_client.submit.assert_called_once()
        assert result['job'] == mock_client.submit.return_value
        assert result['output_crs'] == 'EPSG:3031'

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_without_scale_extent_ignores_spatial_extent(self, mock_get_client):
        """Test that the spatial extent is not checked for requests without a scale extent"""
        mock_client = Mock()
        mock_get_client.return_value = mock_client

        result = submit_harmony_job(
            'UAT', 'C1234567890-POCLOUD', 'test_collection', 'G1234567890-POCLOUD',
            'test_granule', 'variable', 1024, 512, 'EPSG:4326', {'config': {'format': 'image/png'}},
            'bucket', 'path', granule_umm_json=NISAR_SOUTH_POLE_UMM_G
        )

        mock_client.submit.assert_called_once()
        assert result is not None

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_uses_configured_scale_extent(self, mock_get_client):
        """Test that the scale extent from the dataset configuration is the one the granule is checked against"""
        mock_get_client.return_value = Mock()
        # A quadrant of the south polar grid that does not contain the NISAR granule
        big_config = {'config': {'scaleExtentPolar': [0, 0, 4194303, 4194303]}}

        result = submit_harmony_job(
            'UAT', 'C1234567890-ASF', 'NISAR_L2_GCOV_BETA_V1', 'G1283005027-ASF',
            'test_granule', 'HHHH', 1024, 1024, 'EPSG:3031', big_config,
            'bucket', 'path', granule_umm_json=NISAR_SOUTH_POLE_UMM_G
        )

        assert result is None
        mock_get_client.assert_not_called()

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_scale_extent_from_harmony_keywords(self, mock_get_client):
        """Test that a scale extent set through harmonyKeywords is also checked"""
        mock_get_client.return_value = Mock()
        big_config = {'config': {'reprojection': True, 'harmonyKeywords': {'scale_extent': [-10, -10, 10, 10]}}}

        result = submit_harmony_job(
            'UAT', 'C1234567890-ASF', 'NISAR_L2_GCOV_BETA_V1', 'G1283005027-ASF',
            'test_granule', 'HHHH', 1024, 512, 'EPSG:4326', big_config,
            'bucket', 'path', granule_umm_json=NISAR_SOUTH_POLE_UMM_G
        )

        assert result is None
        mock_get_client.assert_not_called()

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    def test_submit_harmony_job_without_granule_umm_json(self, mock_get_client):
        """Test that a job is still submitted when the granule's UMM-G is not available"""
        mock_client = Mock()
        mock_get_client.return_value = mock_client

        result = submit_harmony_job(
            'UAT', 'C1234567890-ASF', 'NISAR_L2_GCOV_BETA_V1', 'G1283005027-ASF',
            'test_granule', 'HHHH', 1024, 1024, 'EPSG:3413', {'config': {}},
            'bucket', 'path'
        )

        mock_client.submit.assert_called_once()
        assert result is not None


class TestGranuleIntersectsScaleExtent:
    """Test cases for granule_intersects_scale_extent function"""

    @pytest.mark.parametrize('output_crs, expected', [('EPSG:3413', False), ('EPSG:3031', True)])
    def test_nisar_south_pole_gpolygon(self, output_crs, expected):
        """A granule near the south pole is only within the south polar extent"""
        assert granule_intersects_scale_extent(NISAR_SOUTH_POLE_UMM_G, output_crs, DEFAULT_SCALE_EXTENT_POLAR) is expected

    @pytest.mark.parametrize('output_crs, expected', [('EPSG:3413', True), ('EPSG:3031', False)])
    def test_england_bounding_rectangle(self, output_crs, expected):
        """A granule over England is only within the north polar extent"""
        assert granule_intersects_scale_extent(ENGLAND_UMM_G, output_crs, DEFAULT_SCALE_EXTENT_POLAR) is expected

    @pytest.mark.parametrize('output_crs', ['EPSG:3413', 'EPSG:3031'])
    def test_global_bounding_rectangle(self, output_crs):
        """A global granule is within both polar extents"""
        umm_g = _bounding_rectangle(-180, -90, 180, 90)
        assert granule_intersects_scale_extent(umm_g, output_crs, DEFAULT_SCALE_EXTENT_POLAR)

    @pytest.mark.parametrize('output_crs, expected', [('EPSG:3413', True), ('EPSG:3031', False)])
    def test_bounding_rectangle_crossing_antimeridian(self, output_crs, expected):
        """A bounding rectangle whose west bound is greater than its east bound crosses the antimeridian"""
        umm_g = _bounding_rectangle(170, 70, -170, 80)
        assert granule_intersects_scale_extent(umm_g, output_crs, DEFAULT_SCALE_EXTENT_POLAR) is expected

    def test_bounding_rectangle_reaching_pole(self):
        """A bounding rectangle with an edge on the pole is within that pole's extent"""
        umm_g = _bounding_rectangle(-180, 60, 180, 90)
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)

    def test_wide_band_in_opposite_hemisphere(self):
        """
        A wide band of northern latitudes projects to an arc around the south pole in EPSG:3031, the arc's bounding
        box overlaps the extent but the arc itself does not
        """
        umm_g = _bounding_rectangle(-170, 10, -10, 70)
        assert not granule_intersects_scale_extent(umm_g, 'EPSG:3031', DEFAULT_SCALE_EXTENT_POLAR)

    def test_custom_scale_extent(self):
        """The granule is compared with the given scale extent rather than the default"""
        # The NISAR granule projects to approximately x=-260000, y=540000 in EPSG:3031
        assert granule_intersects_scale_extent(NISAR_SOUTH_POLE_UMM_G, 'EPSG:3031', [-1000000, 0, 0, 1000000])
        assert not granule_intersects_scale_extent(NISAR_SOUTH_POLE_UMM_G, 'EPSG:3031', [0, 0, 1000000, 1000000])

    def test_gpolygon_encircling_opposite_pole(self):
        """A polygon around the south pole can not be represented in EPSG:3413, so it is assumed to intersect"""
        ring = [(lon, -80) for lon in (0, 90, 180, -90, 0)]
        umm_g = _umm_geometry(GPolygons=[{'Boundary': {'Points': _umm_points(ring)}}])
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)

    def test_gpolygon_crossing_antimeridian(self):
        """A polygon crossing the antimeridian in the Arctic is compared without wrapping around the globe"""
        ring = [(175, 70), (-175, 70), (-175, 75), (175, 75), (175, 70)]
        umm_g = _umm_geometry(GPolygons=[{'Boundary': {'Points': _umm_points(ring)}}])
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)
        assert not granule_intersects_scale_extent(umm_g, 'EPSG:3031', DEFAULT_SCALE_EXTENT_POLAR)

    def test_line_follows_great_circle(self):
        """
        Both ends of this line lie outside the north polar extent, but the great circle between them passes through
        it at about 61N
        """
        umm_g = _umm_geometry(Lines=[{'Points': _umm_points([(-120, 25), (30, 25)])}])
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)
        assert not granule_intersects_scale_extent(umm_g, 'EPSG:3031', DEFAULT_SCALE_EXTENT_POLAR)

    @pytest.mark.parametrize('output_crs, expected', [('EPSG:3413', False), ('EPSG:3031', True)])
    def test_points(self, output_crs, expected):
        """Point geometries are checked"""
        umm_g = _umm_geometry(Points=[{'Longitude': 166.67, 'Latitude': -77.85}])
        assert granule_intersects_scale_extent(umm_g, output_crs, DEFAULT_SCALE_EXTENT_POLAR) is expected

    def test_any_shape_inside_extent(self):
        """A granule with several shapes intersects if any of them does"""
        umm_g = _umm_geometry(Points=_umm_points([(0, -80), (0, 80)]))
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)

    @pytest.mark.parametrize('scale_extent, expected', [
        ([-180, -90, -175, 90], True),
        ([-10, -90, 10, 90], False),
    ])
    def test_geographic_scale_extent_across_antimeridian(self, scale_extent, expected):
        """A geographic scale extent is compared on both sides of the antimeridian"""
        umm_g = _bounding_rectangle(170, -10, -170, 10)
        assert granule_intersects_scale_extent(umm_g, 'EPSG:4326', scale_extent) is expected

    @pytest.mark.parametrize('umm_g', [
        None,
        {},
        {'SpatialExtent': {'HorizontalSpatialDomain': {'Orbit': {}}}},
        _umm_geometry(),
    ])
    def test_missing_geometry_assumed_to_intersect(self, umm_g):
        """A granule without a usable geometry is assumed to intersect"""
        assert granule_intersects_scale_extent(umm_g, 'EPSG:3413', DEFAULT_SCALE_EXTENT_POLAR)

    def test_unknown_crs_assumed_to_intersect(self):
        """A granule is assumed to intersect when the output CRS can not be interpreted"""
        assert granule_intersects_scale_extent(NISAR_SOUTH_POLE_UMM_G, 'not-a-crs', DEFAULT_SCALE_EXTENT_POLAR)


class TestGenerateHarmonyRequest:
    """Test cases for generate_harmony_request function"""

    def test_generate_harmony_request_with_defaults(self):
        """Test harmony request generation with default values"""
        collection_concept_id = 'C1234567890-POCLOUD'
        granule_concept_id = 'G1234567890-POCLOUD'
        variable = 'temperature'
        output_width = 512
        output_height = 256
        output_crs = 'EPSG:4326'
        big_config = {
            'config': {
                'width': 512,
                'height': 256
            }
        }
        destination_bucket_url = 's3://test-bucket/path/collection/20230515'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result, Request)
        assert result.collection.id == collection_concept_id
        assert result.granule_id == [granule_concept_id]
        assert result.variables == [variable]
        assert result.width == 512
        assert result.height == 256
        assert result.format == 'image/png'  # default value
        # assert result.crs == 'EPSG:4326'  # default value
        assert result.destination_url == destination_bucket_url

    def test_generate_harmony_request_with_custom_format_and_crs(self):
        """Test harmony request generation with custom format and CRS"""
        collection_concept_id = 'C9876543210-POCLOUD'
        granule_concept_id = 'G9876543210-POCLOUD'
        variable = 'chlorophyll_a'
        output_crs = 'EPSG:3857'
        output_width = 512
        output_height = 512
        big_config = {
            'config': {
                'format': 'image/jpeg',
                'outputCrs': 'EPSG:3857'
            }
        }
        destination_bucket_url = 's3://custom-bucket/custom-path/collection/20231201'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result, Request)
        assert result.collection.id == collection_concept_id
        assert result.granule_id == [granule_concept_id]
        assert result.variables == [variable]
        assert result.width == 512
        assert result.height == 512
        assert result.format == 'image/jpeg'
        assert result.crs == 'EPSG:3857'
        assert result.destination_url == destination_bucket_url

    def test_generate_harmony_request_with_all_parameters(self):
        """Test harmony request generation with all possible parameters"""
        collection_concept_id = 'C5555555555-DATACENTER'
        granule_concept_id = 'G5555555555-DATACENTER'
        variable = 'sea_surface_temperature'
        output_crs = 'EPSG:3413'
        output_width = 2048
        output_height = 1024
        big_config = {
            'config': {
                'width': 2048,
                'height': 1024,
                'format': 'image/tiff',
            }
        }
        destination_bucket_url = 's3://prod-bucket/harmony-results/sst_collection/20240101'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result, Request)
        assert result.collection.id == collection_concept_id
        assert result.granule_id == [granule_concept_id]
        assert result.variables == [variable]
        assert result.width == 2048
        assert result.height == 1024
        assert result.format == 'image/tiff'
        assert result.crs == 'EPSG:3413'
        assert result.destination_url == destination_bucket_url
        assert result.labels == ['bignbit']

    @pytest.mark.parametrize('output_crs', ['EPSG:3413', 'EPSG:3031'])
    def test_generate_harmony_request_default_polar_scale_extent(self, output_crs):
        """Test that polar requests use the GIBS polar extent when scaleExtentPolar is not configured"""
        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'var', 1024, 1024, output_crs,
            {'config': {}}, 's3://bucket/path'
        )

        assert result.scale_extent == [-4194303, -4194303, 4194303, 4194303]

    def test_generate_harmony_request_configured_polar_scale_extent(self):
        """Test that scaleExtentPolar overrides the default polar extent"""
        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'var', 1024, 1024, 'EPSG:3413',
            {'config': {'scaleExtentPolar': [-1000, -1000, 1000, 1000]}}, 's3://bucket/path'
        )

        assert result.scale_extent == [-1000, -1000, 1000, 1000]

    def test_generate_harmony_request_missing_config_keys(self):
        """Test harmony request generation with missing optional config keys uses defaults"""
        collection_concept_id = 'C1111111111-TEST'
        granule_concept_id = 'G1111111111-TEST'
        variable = 'wind_speed'
        output_crs = 'EPSG:4326'
        output_width = 1024
        output_height = 512
        big_config = {
            'config': {
                'width': 1024,
                'height': 512
            }
        }
        destination_bucket_url = 's3://test-bucket/results/wind/20230301'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert result.format == 'image/png'  # default
        assert result.crs is None  # default
        assert result.interpolation is None  # default
        assert result.width == 1024
        assert result.height == 512
        assert result.labels == ['bignbit']

    def test_generate_harmony_reprojection(self):
        """Test harmony request generation with reprojection keyword uses EPSG:4326"""
        collection_concept_id = 'C1111111111-TEST'
        granule_concept_id = 'G1111111111-TEST'
        variable = 'wind_speed'
        output_crs = 'EPSG:4326'
        output_width = 1024
        output_height = 512
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'reprojection': True
            }
        }
        destination_bucket_url = 's3://test-bucket/results/wind/20230301'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert result.format == 'image/png'  # default
        assert result.crs == 'EPSG:4326'  # default
        assert result.width == 1024
        assert result.height == 512
        assert result.labels == ['bignbit']


    def test_generate_harmony_request_harmony_keywords_passthrough(self):
        """Test that harmonyKeywords are passed through to the harmony request"""
        collection_concept_id = 'C1111111111-TEST'
        granule_concept_id = 'G1111111111-TEST'
        variable = 'wind_speed'
        output_crs = 'EPSG:4326'
        output_width = 1024
        output_height = 512
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'harmonyKeywords': {'interpolation': 'near'}
            }
        }
        destination_bucket_url = 's3://test-bucket/results/wind/20230301'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert result.interpolation == 'near'
        # Keywords not present in harmonyKeywords are unaffected
        assert result.width == 1024
        assert result.height == 512
        assert result.labels == ['bignbit']

    def test_generate_harmony_request_harmony_keywords_override(self):
        """Test that harmonyKeywords intentionally override previously-set keywords"""
        collection_concept_id = 'C1111111111-TEST'
        granule_concept_id = 'G1111111111-TEST'
        variable = 'wind_speed'
        output_crs = 'EPSG:4326'
        output_width = 1024
        output_height = 512
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'format': 'image/png',
                'harmonyKeywords': {
                    'format': 'image/tiff',
                    'width': 256,
                    'height': 128
                }
            }
        }
        destination_bucket_url = 's3://test-bucket/results/wind/20230301'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert result.format == 'image/tiff'
        assert result.width == 256
        assert result.height == 128

    def test_generate_harmony_request_harmony_keywords_ignored_when_not_dict(self):
        """Test that a non-dict harmonyKeywords value is ignored"""
        collection_concept_id = 'C1111111111-TEST'
        granule_concept_id = 'G1111111111-TEST'
        variable = 'wind_speed'
        output_crs = 'EPSG:4326'
        output_width = 1024
        output_height = 512
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'harmonyKeywords': 'not-a-dict'
            }
        }
        destination_bucket_url = 's3://test-bucket/results/wind/20230301'

        # A non-dict harmonyKeywords is ignored rather than raising
        generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

    def test_generate_harmony_request_harmony_keywords_dimensions(self):
        """Test that dimensions given as JSON dicts in harmonyKeywords become Dimension objects"""
        big_config = {
            'config': {
                'harmonyKeywords': {
                    'dimensions': [
                        {'name': 'lev', 'min': 10.0, 'max': 20.0},
                        {'name': 'depth', 'max': 5},
                    ]
                }
            }
        }

        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'wind_speed', 1024, 512,
            'EPSG:4326', big_config, 's3://test-bucket/results/wind/20230301'
        )

        assert all(isinstance(dimension, Dimension) for dimension in result.dimensions)
        assert [(d.name, d.min, d.max) for d in result.dimensions] == [('lev', 10.0, 20.0), ('depth', None, 5)]
        assert result.is_valid()

    def test_generate_harmony_request_harmony_keywords_dimensions_invalid_range(self):
        """Test that a dimension with min greater than max produces an invalid request"""
        big_config = {
            'config': {
                'harmonyKeywords': {'dimensions': [{'name': 'lev', 'min': 20.0, 'max': 10.0}]}
            }
        }

        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'wind_speed', 1024, 512,
            'EPSG:4326', big_config, 's3://test-bucket/results/wind/20230301'
        )

        assert not result.is_valid()
        assert 'Dimension minimum value must be less than or equal to the maximum value' in result.error_messages()

    def test_generate_harmony_request_harmony_keywords_dimensions_already_dimension_objects(self):
        """Test that Dimension objects in harmonyKeywords are passed through unchanged"""
        dimension = Dimension('lev', 10.0, 20.0)
        big_config = {'config': {'harmonyKeywords': {'dimensions': [dimension]}}}

        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'wind_speed', 1024, 512,
            'EPSG:4326', big_config, 's3://test-bucket/results/wind/20230301'
        )

        assert result.dimensions == [dimension]

    def test_generate_harmony_request_without_dimensions(self):
        """Test that requests without dimensions in harmonyKeywords have no dimensions"""
        big_config = {'config': {'harmonyKeywords': {'interpolation': 'near'}}}

        result = generate_harmony_request(
            'C1111111111-TEST', 'G1111111111-TEST', 'wind_speed', 1024, 512,
            'EPSG:4326', big_config, 's3://test-bucket/results/wind/20230301'
        )

        assert result.dimensions is None

    def test_generate_harmony_request_collection_object(self):
        """Test that harmony request creates proper Collection object"""
        collection_concept_id = 'C7777777777-POCLOUD'
        granule_concept_id = 'G7777777777-POCLOUD'
        variable = 'precipitation'
        output_width = 1024
        output_height = 512
        output_crs = 'EPSG:4326'
        big_config = {'config': {'width': 256, 'height': 256}}
        destination_bucket_url = 's3://bucket/path'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result.collection, Collection)
        assert result.collection.id == collection_concept_id

    def test_generate_harmony_request_granule_id_list(self):
        """Test that granule_id is properly converted to list"""
        collection_concept_id = 'C8888888888-POCLOUD'
        granule_concept_id = 'G8888888888-POCLOUD'
        variable = 'humidity'
        output_width = 1024
        output_height = 512
        output_crs = 'EPSG:4326'
        big_config = {'config': {'width': 128, 'height': 128}}
        destination_bucket_url = 's3://bucket/path'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result.granule_id, list)
        assert len(result.granule_id) == 1
        assert result.granule_id[0] == granule_concept_id
        assert result.labels == ['bignbit']

    def test_generate_harmony_request_variables_list(self):
        """Test that variables parameter is properly converted to list"""
        collection_concept_id = 'C9999999999-POCLOUD'
        granule_concept_id = 'G9999999999-POCLOUD'
        variable = 'salinity'
        output_crs = 'EPSG:3857'
        output_width = 512
        output_height = 512
        big_config = {'config': {'width': 512, 'height': 512}}
        destination_bucket_url = 's3://bucket/path'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result.variables, list)
        assert len(result.variables) == 1
        assert result.variables[0] == variable
        assert result.labels == ['bignbit']

    def test_generate_harmony_request_comma_separated_variables(self):
        """Test that a comma-separated variable list is properly converted"""
        collection_concept_id = 'C9999999999-POCLOUD'
        granule_concept_id = 'G9999999999-POCLOUD'
        variable = 'u,v'
        output_crs = 'EPSG:3857'
        output_width = 512
        output_height = 512
        big_config = {'config': {'width': 512, 'height': 512}}
        destination_bucket_url = 's3://bucket/path'

        result = generate_harmony_request(
            collection_concept_id, granule_concept_id, variable, output_width, output_height,
            output_crs, big_config, destination_bucket_url
        )

        assert isinstance(result.variables, list)
        assert len(result.variables) == 2
        assert result.variables[0] == 'u'
        assert result.variables[1] == 'v'
        assert result.labels == ['bignbit']


class TestSubmitHarmonyJobIntegration:
    """Integration-style tests for submit_harmony_job module"""

    @patch('bignbit.submit_harmony_job.utils.get_harmony_client')
    @patch('bignbit.submit_harmony_job.datetime')
    def test_full_workflow_integration(self, mock_datetime, mock_get_client):
        """Test the full workflow from parameters to harmony job submission"""
        mock_now = datetime.datetime(2023, 6, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
        mock_datetime.datetime.now.return_value = mock_now
        mock_datetime.timezone.utc = datetime.timezone.utc

        mock_client = Mock()
        mock_job = Mock()
        mock_job.job_id = 'integration-test-job-456'
        mock_client.submit.return_value = mock_job
        mock_client.request_as_url.return_value = 'https://harmony.earthdata.nasa.gov/integration-test'
        mock_get_client.return_value = mock_client

        cmr_env = 'OPS'
        collection_concept_id = 'C1596878748-POCLOUD'
        collection_name = 'MUR-JPL-L4-GLOB-v4.1'
        granule_concept_id = 'G1596878748-POCLOUD'
        granule_id = 'test_granule_integration'
        variable = 'analysed_sst'
        output_width = 1024
        output_height = 512
        output_crs = 'EPSG:3413'
        big_config = {
            'config': {
                'width': 1024,
                'height': 512,
                'format': 'image/png',
                'outputCrs': ['EPSG:4326', 'EPSG:3413']
            }
        }
        bignbit_staging_bucket = 'podaac-sit-svc-internal'
        harmony_staging_path = 'bignbit-cnm-output'

        result = submit_harmony_job(
            cmr_env, collection_concept_id, collection_name, granule_concept_id,
            granule_id, variable, output_width, output_height, output_crs, big_config,
            bignbit_staging_bucket, harmony_staging_path
        )

        # Verify the harmony client was called correctly
        mock_get_client.assert_called_once_with(cmr_env)
        mock_client.submit.assert_called_once()

        # Verify the request object passed to submit
        submitted_request = mock_client.submit.call_args[0][0]
        assert isinstance(submitted_request, Request)
        assert submitted_request.collection.id == collection_concept_id
        assert submitted_request.granule_id == [granule_concept_id]
        assert submitted_request.variables == [variable]
        assert submitted_request.width == 1024
        assert submitted_request.height == 512
        assert submitted_request.format == 'image/png'
        assert submitted_request.crs == 'EPSG:3413'
        assert submitted_request.labels == ['bignbit']

        expected_destination_url = 's3://podaac-sit-svc-internal/bignbit-cnm-output/mur-jpl-l4-glob-v4.1/20230601'
        assert submitted_request.destination_url == expected_destination_url

        # Verify the returned harmony job structure
        assert result['job'] == mock_job
        assert result['granule_id'] == granule_id
        assert result['granule_concept_id'] == granule_concept_id
        assert result['variable'] == variable