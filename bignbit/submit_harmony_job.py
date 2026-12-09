"""Cumulus lambda class to create harmony job"""
import datetime
import itertools
import json
import logging
import math
import os
import urllib.parse

from cumulus_logger import CumulusLogger
from cumulus_process import Process

from harmony import Collection, Dimension, Request
from osgeo import gdal, ogr, osr
from bignbit import utils

CUMULUS_LOGGER = CumulusLogger('submit_harmony_job')

# Default scaleExtent used by GIBS for the polar projections (EPSG:3413 and EPSG:3031). Normally this is
# is 4194304 m, but it's 1m smaller to avoid precision errors.
DEFAULT_SCALE_EXTENT_POLAR = [-4194303, -4194303, 4194303, 4194303]

# Maximum spacing, in degrees, of the points used to approximate the edges of a granule's geometry before it is
# projected into the output CRS
DENSIFY_STEP_DEGREES = 0.1

# Projected coordinates larger than this (in the units of the output CRS) mean the granule reaches, or nearly
# reaches, a point the projection cannot represent, such as the opposite pole of a polar stereographic projection
MAX_PROJECTED_COORDINATE = 1e10


class CMA(Process):
    """Cumulus class to submit a harmony job"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logger = CUMULUS_LOGGER

    def process(self):
        """
        1. Build harmony request for input variable, collection concept id, and granule concept id
        2. Submit request
        3. Put harmony job id into the output payload

        Returns
        ----------
        CMA message
        """

        cmr_env = self.config.get('cmr_environment')
        collection_concept_id = self.config.get('collection_concept_id')
        collection_name = self.config.get('collection').get('name')
        granule = self.config.get('granule')
        if 'cmrConceptId' in granule:
            granule_concept_id = granule.get('cmrConceptId')
        else:
            granule_concept_id = urllib.parse.urlparse(granule.get('cmrLink')).path.rstrip('/').split('/')[-1].split('.')[0]
        granule_id = granule.get('granuleId')
        current_variable = self.config.get('current_variable')
        variable = current_variable.get('id')
        current_crs = self.config.get('current_crs')
        big_config = self.config.get('big_config')
        output_width, output_height = determine_output_dimensions(big_config, current_crs)
        bignbit_staging_bucket = self.config.get('bignbit_staging_bucket')
        harmony_staging_path = self.config.get('harmony_staging_path')
        granule_umm_json = self.input.get('granule_umm_json')

        harmony_job = submit_harmony_job(cmr_env, collection_concept_id, collection_name, granule_concept_id,
                                         granule_id, variable, output_width, output_height, current_crs, big_config,
                                         bignbit_staging_bucket, harmony_staging_path, granule_umm_json=granule_umm_json)
        # harmony_job is None when no job was submitted, so the workflow then skips checking the job status
        self.input['harmony_job'] = harmony_job
        return self.input


def submit_harmony_job(cmr_env, collection_concept_id, collection_name, granule_concept_id, granule_id, variable,
                       output_width, output_height, output_crs, big_config, bignbit_staging_bucket, harmony_staging_path,
                       *, granule_umm_json=None):
    """
    Generate harmony job and returns harmony job id

    If the request has a scale extent and the granule's spatial extent (from granule_umm_json) lies entirely outside
    of it, the job would produce an empty image, so it is not submitted and None is returned.
    """

    destination_bucket_url = f's3://{bignbit_staging_bucket}/{harmony_staging_path}/{collection_name}/{datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")}'.lower()
    harmony_request = generate_harmony_request(collection_concept_id, granule_concept_id, variable, output_width, output_height, output_crs,
                                               big_config, destination_bucket_url)

    if harmony_request.scale_extent and harmony_request.crs and not granule_intersects_scale_extent(
            granule_umm_json, harmony_request.crs, harmony_request.scale_extent):
        CUMULUS_LOGGER.info("Not submitting Harmony request for granule {} variable {}: the granule lies outside of the "
                            "scale extent {} in {}", granule_id, variable, harmony_request.scale_extent, harmony_request.crs)
        return None

    harmony_client = utils.get_harmony_client(cmr_env)
    CUMULUS_LOGGER.info("Submitting Harmony request: {}", harmony_client.request_as_url(harmony_request))
    job = harmony_client.submit(harmony_request)
    harmony_job = {
        'job': job,
        'granule_id': granule_id,
        'granule_concept_id': granule_concept_id,
        'variable': variable,
        'output_crs': output_crs,
    }

    return harmony_job


def determine_output_dimensions(big_config, output_crs):
    """Set the output width and height of the browse image based on config and projection."""
    big_width = big_config['config'].get('width')
    big_height = big_config['config'].get('height')
    if not big_width or not big_height:
        return big_width, big_height

    if output_crs.upper() == "EPSG:4326":
        if big_width == big_height or big_width < big_height:
            output_width = 2 * big_height
        else:
            output_width = big_width
        output_height = big_height
    else:
        output_width = min(big_width, big_height)
        output_height = min(big_width, big_height)
    return (output_width, output_height)


def generate_harmony_request(collection_concept_id, granule_concept_id, variable, output_width, output_height, output_crs, big_config, destination_bucket_url):
    """Generate the harmony request to be made and return request object"""
    if ',' in variable:
        variable_list = variable.split(',')
    else:
        variable_list = [variable]

    kwargs = {
        'collection': Collection(id=collection_concept_id),
        'granule_id': [granule_concept_id],
        'variables': variable_list,
        'format': big_config['config'].get('format', 'image/png'),
        'destination_url': destination_bucket_url,
        'labels': ['bignbit']
    }
    # Workaround to prevent sending harmony requests that are
    # equirectangular projection through the reproject service.
    # Avoids unnecessary processing and errors for some collections
    # that do not support reprojection.
    if output_crs.upper() != 'EPSG:4326' or big_config['config'].get('reprojection', False):
        kwargs['crs'] = output_crs
        # Use the scaleExtent either from datasetConfig or use the
        # default values from GIBS
        if output_crs.upper() == "EPSG:3413" or output_crs.upper() == "EPSG:3031":
            kwargs['scale_extent'] = big_config['config'].get(
                'scaleExtentPolar',
                DEFAULT_SCALE_EXTENT_POLAR
            )
    if output_height and output_width:
        kwargs['height'] = output_height
        kwargs['width'] = output_width

    if 'harmonyKeywords' in big_config['config'] and isinstance(big_config['config']['harmonyKeywords'], dict):
        # Allow harmonyKeywords to intentionally override other keywords previously set
        kwargs.update(big_config['config']['harmonyKeywords'])

    # Dimensions read from a JSON config are dicts, but harmony-py expects Dimension objects
    if kwargs.get('dimensions'):
        kwargs['dimensions'] = [
            Dimension(**dimension) if isinstance(dimension, dict) else dimension
            for dimension in kwargs['dimensions']
        ]

    request = Request(**kwargs)
    return request


def granule_intersects_scale_extent(granule_umm_json, output_crs, scale_extent):
    """
    Determine whether a granule's spatial extent overlaps the scale extent of a Harmony request.

    The scale extent is given in the units of the output CRS (meters for the polar stereographic projections), while
    the granule's UMM-G SpatialExtent is in geographic longitude and latitude, so the edges of the granule's geometry
    are densified and projected into the output CRS before being compared with the scale extent.

    The check is conservative: it returns True whenever an overlap can not be ruled out, for example when the granule
    has no geometry, a polygon encircles a pole, or the granule reaches a point the output CRS can not represent.

    Parameters
    ----------
    granule_umm_json: dict
        UMM-G record of the granule
    output_crs: str
        CRS of the Harmony output, for example 'EPSG:3413'
    scale_extent: list
        [xmin, ymin, xmax, ymax] of the Harmony output, in the units of output_crs

    Returns
    -------
    bool
        False only if the granule lies entirely outside of the scale extent
    """
    osr.UseExceptions()
    ogr.UseExceptions()

    shapes = _granule_shapes(granule_umm_json)
    if not shapes:
        return True

    source = osr.SpatialReference()
    source.ImportFromEPSG(4326)
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target = osr.SpatialReference()
    try:
        target.SetFromUserInput(output_crs)
    except RuntimeError:
        CUMULUS_LOGGER.warning("Unable to interpret CRS {}, assuming the granule is within the scale extent", output_crs)
        return True
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(source, target)

    xmin, ymin, xmax, ymax = scale_extent
    # Longitudes are not normalized to [-180, 180] by the projection, so a geographic scale extent is also compared
    # one revolution to either side
    offsets = (-360, 0, 360) if target.IsGeographic() else (0,)
    extent_boxes = [_box(xmin + offset, ymin, xmax + offset, ymax) for offset in offsets]

    return any(_shape_intersects(kind, points, transform, extent_boxes) for kind, points in shapes)


def _shape_intersects(kind, points, transform, extent_boxes):
    """
    Determine whether one shape of a granule, projected with transform, intersects any of the extent boxes. Returns
    True when that can not be determined.
    """
    # Rings have unwrapped longitudes, so one that does not end at its starting longitude encircles a pole
    if kind == 'Polygon' and abs(points[-1][0] - points[0][0]) > 180:
        return True

    try:
        projected = [point[:2] for point in transform.TransformPoints(points)]
    except RuntimeError:
        return True
    if not all(math.isfinite(c) and abs(c) < MAX_PROJECTED_COORDINATE for point in projected for c in point):
        return True
    if kind == 'Polygon':
        # Longitudes -180 and 180 can project to slightly different points
        projected[-1] = projected[0]

    with gdal.quiet_errors():
        geometry = _ogr_geometry(kind, projected)
        if not geometry.IsValid():
            # A degenerate ring (for example a bounding rectangle with an edge on the pole) can not be tested
            # reliably, so fall back to its bounding box
            min_x, max_x, min_y, max_y = geometry.GetEnvelope()
            geometry = _box(min_x, min_y, max_x, max_y)
        return any(geometry.Intersects(extent_box) for extent_box in extent_boxes)


def _granule_shapes(granule_umm_json):
    """
    Build the shapes of a granule's UMM-G horizontal geometry as (kind, points) tuples, where kind is 'Polygon',
    'LineString' or 'Point' and points are densified (longitude, latitude) tuples with unwrapped longitudes.
    """
    try:
        geometry = granule_umm_json['SpatialExtent']['HorizontalSpatialDomain']['Geometry']
    except (KeyError, TypeError):
        return []

    shapes = []
    for rectangle in geometry.get('BoundingRectangles', []):
        west = rectangle['WestBoundingCoordinate']
        south = rectangle['SouthBoundingCoordinate']
        east = rectangle['EastBoundingCoordinate']
        north = rectangle['NorthBoundingCoordinate']
        if east < west:
            # The rectangle crosses the antimeridian
            east += 360
        corners = [(west, south), (east, south), (east, north), (west, north), (west, south)]
        shapes.append(('Polygon', _densify(corners, _interpolate_linear)))

    for polygon in geometry.get('GPolygons', []):
        points = _umm_points(polygon['Boundary']['Points'])
        if points[0] != points[-1]:
            points.append(points[0])
        # Holes (ExclusiveZone) are ignored, which can only make the granule appear larger
        shapes.extend(_path_shapes('Polygon', points))

    for line in geometry.get('Lines', []):
        shapes.extend(_path_shapes('LineString', _umm_points(line['Points'])))

    for point in _umm_points(geometry.get('Points', [])):
        shapes.append(('Point', [point]))

    return shapes


def _path_shapes(kind, points):
    """
    UMM-G does not record whether the edges of polygons and lines are great circle arcs (GEODETIC collections) or
    straight lines in longitude and latitude (CARTESIAN collections), so return a shape for each interpretation.
    CARTESIAN edges can not cross the antimeridian, so that interpretation is left out for paths that do.
    """
    shapes = [(kind, _densify(points, _interpolate_great_circle))]
    if all(abs(end[0] - start[0]) <= 180 for start, end in itertools.pairwise(points)):
        shapes.append((kind, _densify(points, _interpolate_linear)))
    return shapes


def _umm_points(umm_points):
    """Convert UMM-G points to (longitude, latitude) tuples"""
    return [(point['Longitude'], point['Latitude']) for point in umm_points]


def _densify(points, interpolate):
    """Insert points along each edge of a path and unwrap its longitudes so that it does not jump at the antimeridian"""
    densified = []
    for start, end in itertools.pairwise(points):
        densified.extend(interpolate(start, end))
    densified.append(points[-1])

    unwrapped = [densified[0]]
    for lon, lat in densified[1:]:
        previous_lon = unwrapped[-1][0]
        unwrapped.append((previous_lon + (lon - previous_lon + 180) % 360 - 180, lat))
    return unwrapped


def _interpolate_linear(start, end):
    """Points along a straight line in longitude and latitude from start (inclusive) to end (exclusive)"""
    d_lon = end[0] - start[0]
    d_lat = end[1] - start[1]
    steps = max(1, math.ceil(max(abs(d_lon), abs(d_lat)) / DENSIFY_STEP_DEGREES))
    return [(start[0] + d_lon * i / steps, start[1] + d_lat * i / steps) for i in range(steps)]


def _interpolate_great_circle(start, end):
    """Points along the great circle arc from start (inclusive) to end (exclusive)"""
    v_start = _unit_vector(start)
    v_end = _unit_vector(end)
    angle = math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(v_start, v_end)))))
    if math.sin(angle) < 1e-12:
        # Coincident (or antipodal, which is not a valid UMM-G edge) points
        return [start]

    steps = max(1, math.ceil(math.degrees(angle) / DENSIFY_STEP_DEGREES))
    points = []
    for i in range(steps):
        fraction = i / steps
        weight_start = math.sin((1 - fraction) * angle) / math.sin(angle)
        weight_end = math.sin(fraction * angle) / math.sin(angle)
        x, y, z = (weight_start * a + weight_end * b for a, b in zip(v_start, v_end))
        points.append((math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))))
    return points


def _unit_vector(point):
    """Cartesian unit vector of a (longitude, latitude) point on a sphere"""
    lon, lat = (math.radians(c) for c in point)
    return math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)


def _ogr_geometry(kind, points):
    """Build an OGR geometry of the given kind from a list of (x, y) points"""
    coordinates = {'Point': points[0], 'LineString': points, 'Polygon': [points]}[kind]
    return ogr.CreateGeometryFromJson(json.dumps({'type': kind, 'coordinates': coordinates}))


def _box(xmin, ymin, xmax, ymax):
    """Build an OGR polygon for a rectangle"""
    return _ogr_geometry('Polygon', [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax), (xmin, ymin)])


def lambda_handler(event, context):
    """handler that gets called by aws lambda
    Parameters
    ----------
    event: dictionary
        event from a lambda call
    context: dictionary
        context from a lambda call
    Returns
    ----------
        dict
            A CMA json message
    """

    levels = {
        'critical': logging.CRITICAL,
        'error': logging.ERROR,
        'warn': logging.WARNING,
        'warning': logging.WARNING,
        'info': logging.INFO,
        'debug': logging.DEBUG
    }

    logging_level = os.environ.get('LOGGING_LEVEL', 'info')
    CUMULUS_LOGGER.logger.setLevel(levels.get(logging_level, 'info'))
    CUMULUS_LOGGER.setMetadata(event, context)

    return CMA.cumulus_handler(event, context=context)


if __name__ == "__main__":
    CMA()
