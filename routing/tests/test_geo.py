import numpy as np
from django.test import SimpleTestCase

from routing.geo import haversine_miles, project_onto_route, resample, simplify


class GeoTests(SimpleTestCase):
    def test_haversine_known_distance(self):
        # New York City -> Los Angeles, great-circle ~2,445 miles
        self.assertAlmostEqual(float(haversine_miles(40.7128, -74.0060, 34.0522, -118.2437)), 2445, delta=5)

    def test_resample_spacing_and_length(self):
        line = np.array([[40.0, -100.0], [40.0, -99.0], [41.0, -99.0]])
        pts, cum = resample(line, step_miles=0.5)
        expected = float(haversine_miles(40, -100, 40, -99) + haversine_miles(40, -99, 41, -99))
        self.assertAlmostEqual(cum[-1], expected, places=6)
        self.assertTrue(np.all(np.diff(cum) <= 0.5 + 1e-9))
        np.testing.assert_allclose(pts[-1], line[-1])

    def test_project_onto_route(self):
        line = np.array([[40.0, -100.0], [40.0, -98.0]])  # ~106 miles due east
        pts, cum = resample(line, 0.5)
        lat = np.array([40.05, 40.0, 41.0])  # ~3.5 mi north of the middle, on the end, far away
        lng = np.array([-99.0, -98.0, -99.0])
        within, mile, offset = project_onto_route(pts, cum, lat, lng, max_offset_miles=10)
        self.assertEqual(within.tolist(), [True, True, False])
        self.assertAlmostEqual(mile[0], cum[-1] / 2, delta=0.5)
        self.assertAlmostEqual(offset[0], 3.45, delta=0.1)
        self.assertAlmostEqual(mile[1], cum[-1], delta=0.5)

    def test_simplify_keeps_endpoints_and_corners(self):
        line = np.array([[0, 0], [0, 1], [0, 2], [1, 2], [2, 2]], dtype=float)
        out = simplify(line, tolerance_deg=0.01)
        self.assertEqual(out.tolist(), [[0, 0], [0, 2], [2, 2]])
