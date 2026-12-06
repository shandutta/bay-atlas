"""Autocomplete tests use local fixtures, never a public geocoder."""
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse

import address_suggest as subject
from server import AtlasServer


def feature(**changes):
    value = {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [-122.25, 37.8]},
             'properties': {'countrycode': 'US', 'state': 'California', 'housenumber': '1',
                            'street': 'Synthetic Civic Plaza', 'city': 'Oakland', 'postcode': '94612',
                            'name': 'Synthetic Civic Building', 'type': 'house'}}
    return dict(value, **changes)


def street_feature(name='Example Avenue', city='Berkeley', postcode='94707', lat=37.89, lng=-122.28):
    return {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [lng, lat]},
            'properties': {'countrycode': 'US', 'state': 'California', 'type': 'street',
                           'osm_key': 'highway', 'name': name, 'city': city, 'postcode': postcode}}


class Clock:
    def __init__(self):
        self.at, self.sleeps = 100.0, []

    def now(self):
        return self.at

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.at += seconds


class SuggestionsTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.calls, self.sales = [], []
        self.payload = {'features': [feature()]}
        self.fail = False

        def opener(request, timeout):
            self.calls.append((request, timeout, self.clock.at))
            if self.fail:
                raise URLError('private query must not escape through an exception')
            return io.BytesIO(json.dumps(self.payload).encode())

        self.service = subject.AddressSuggestions(lambda: {'sales': self.sales}, opener=opener,
                                                  clock=self.clock.now, sleep=self.clock.sleep)

    def test_public_results_have_geocode_shape_and_attribution(self):
        result = self.service.search('1 Synthetic Civic')
        row = result['results'][0]
        self.assertEqual(row['display_name'], '1 Synthetic Civic Plaza, Oakland, CA 94612')
        self.assertEqual(row['lat'], 37.8)
        self.assertEqual(row['lng'], -122.25)
        self.assertEqual(row['precision'], 'Mapped street address')
        self.assertTrue(row['address_level'])
        self.assertEqual(row['street_address'], '1 Synthetic Civic Plaza')
        self.assertIn('OpenStreetMap', result['attribution']['label'])
        self.assertIn('Photon (komoot)', result['notice'])

    def test_query_uses_fixed_https_host_country_bbox_layers_and_limit(self):
        self.service.search('1 Synthetic Civic')
        request, timeout, _ = self.calls[0]
        parsed = urlparse(request.full_url)
        self.assertEqual((parsed.scheme, parsed.hostname), ('https', 'photon.komoot.io'))
        params = parse_qs(parsed.query)
        self.assertEqual(params['q'], ['1 Synthetic Civic'])
        self.assertEqual(params['bbox'], ['-123.6,36.8,-121.15,38.9'])
        self.assertEqual(params['layer'], ['house', 'street'])
        self.assertEqual(params['limit'], ['5'])
        self.assertEqual(params['countrycode'], ['US'])
        self.assertEqual(timeout, 8)

    def test_invalid_queries_never_send_network_requests(self):
        for query in ['', 'ab', 'x' * 121, '123 Main\nOakland', '123 Main\x00', None, '------']:
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    self.service.search(query)
        self.assertFalse(self.calls)

    def test_cache_normalizes_case_and_whitespace_and_expires(self):
        self.service.search('1 Synthetic Civic')
        result = self.service.search('  1   SYNTHETIC CIVIC  ')
        self.assertTrue(result['cached'])
        self.assertEqual(len(self.calls), 1)
        self.clock.at += subject.CACHE_TTL_SECONDS + 1
        self.service.search('1 Synthetic Civic')
        self.assertEqual(len(self.calls), 2)

    def test_cache_has_bounded_entries(self):
        with patch.object(subject, 'MAX_CACHE_ENTRIES', 3):
            for index in range(5):
                self.service.search('123 Test ' + str(index))
        self.assertEqual(len(self.service._cache), 3)
        self.assertNotIn('123 test 0', self.service._cache)

    def test_empty_suggestions_expire_before_positive_results(self):
        self.payload = {'features': []}
        result = self.service.search('100 Example Street')
        self.assertEqual(result['status'], 'no_match')
        self.assertIn('city or ZIP', result['message'])
        self.assertTrue(self.service.search('100 Example Street')['cached'])
        self.clock.at += subject.NEGATIVE_CACHE_TTL_SECONDS + 1
        self.payload = {'features': [feature()]}
        result = self.service.search('100 Example Street')
        self.assertFalse(result['cached'])
        self.assertEqual(result['status'], 'matched')

    def test_all_outbound_requests_are_spaced_over_one_second(self):
        self.service.search('1 Synthetic Civic')
        self.service.search('125 Example Oakland')
        self.service.search('123 Main Berkeley')
        self.assertEqual(len(self.calls), 3)
        self.assertGreaterEqual(self.calls[1][2] - self.calls[0][2], 1.0)
        self.assertGreaterEqual(self.calls[2][2] - self.calls[1][2], 1.0)

    def test_local_prefix_matching_omits_suffix_and_resolves_coordinates(self):
        self.sales.extend([
            {'address': '100 Example View Drive, Lafayette, CA 94549', 'lat': 37.9, 'lng': -122.1},
            {'address': '1009 Example View Drive, Lafayette, CA 94549', 'lat': 37.91, 'lng': -122.1},
        ])
        result = self.service.search('100 Exam View')
        local = result['results'][0]
        self.assertEqual(local['source'], 'Local sale records')
        self.assertEqual(local['lat'], 37.9)
        self.assertTrue(local['display_name'].startswith('100 Example'))
        self.assertFalse(any(row['display_name'].startswith('1009') for row in result['results']))

    def test_exact_local_address_needs_no_external_query(self):
        address = '100 Example View Drive, Lafayette, CA 94549'
        self.sales.append({'address': address, 'lat': 37.9, 'lng': -122.1})
        result = self.service.search(address)
        self.assertEqual(result['remote_status'], 'not_needed')
        self.assertFalse(self.calls)

    def test_local_index_handles_word_order_prefixes_and_dataset_replacement(self):
        self.sales = [{'address': '100 Example View Drive, Oakland, CA', 'lat': 37.8, 'lng': -122.25},
                      {'address': '1009 Example View Drive, Oakland, CA', 'lat': 37.81, 'lng': -122.25},
                      {'address': '100 Different Street, Berkeley, CA', 'lat': 37.82, 'lng': -122.25}]
        for query in ('100 Exa View', 'View 100 Exa', '100 Oakland Dr'):
            with self.subTest(query=query):
                results = self.service._local(query)
                self.assertEqual(len(results), 1)
                self.assertTrue(results[0]['display_name'].startswith('100 Example'))
        self.assertEqual(self.service._local('100 Berk')[0]['lat'], 37.82)
        self.sales = [{'address': '100 New Street, Oakland, CA', 'lat': 37.83, 'lng': -122.25}]
        self.assertFalse(self.service._local('100 Exa View'))
        self.assertEqual(self.service._local('100 New')[0]['lat'], 37.83)

    def test_submitted_search_filters_before_local_limit_and_checks_remote_ambiguity(self):
        self.sales = [{'address': f'100 Example {extra}Road, Oakland, CA', 'lat': 37.8, 'lng': -122.25}
                      for extra in ('', 'Cove ', 'Ridge ', 'View ', 'Vista ')]
        remote = feature()
        remote['properties'].update(housenumber='100', street='Example Road', city='Berkeley', postcode='94704')
        self.payload = {'features': [remote]}
        result = self.service.search('100 Example Road', precise_only=True)
        self.assertEqual(len(self.calls), 1, 'submitted lookup must not inherit the autocomplete local-only cutoff')
        self.assertEqual(len(result['results']), 2)
        self.assertIn('Oakland', result['results'][0]['display_name'])
        self.assertIn('Berkeley', result['results'][1]['display_name'])

    def test_submitted_search_does_not_let_loose_matches_hide_an_exact_local_address(self):
        self.sales = [{'address': f'100 Example {extra}Road, Oakland, CA', 'lat': 37.8, 'lng': -122.25}
                      for extra in ('Cove ', 'Ridge ', 'View ', 'Vista ', 'Long ', '')]
        self.payload = {'features': []}
        result = self.service.search('100 Example Road', precise_only=True)
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(result['results'][0]['street_address'], '100 Example Road')

    def test_failed_remote_keeps_local_matches_without_echoing_error(self):
        self.sales.append({'address': '100 Example View Drive, Lafayette, CA 94549', 'lat': 37.9, 'lng': -122.1})
        self.fail = True
        result = self.service.search('100 Example')
        self.assertEqual(result['remote_status'], 'unavailable')
        self.assertEqual(len(result['results']), 1)
        self.assertNotIn('private query', json.dumps(result))
        self.assertFalse(self.service._cache)

    def test_failed_remote_without_local_results_reports_unavailable(self):
        self.fail = True
        result = self.service.search('100 Example Street')
        self.assertEqual(result['status'], 'unavailable')
        self.assertIn('temporarily unavailable', result['message'])
        self.assertNotIn('private query', json.dumps(result))

    def test_non_address_results_are_marked_approximate(self):
        item = feature()
        del item['properties']['housenumber']
        item['properties']['name'] = 'Synthetic Civic Plaza'
        item['properties']['type'] = 'street'
        self.payload = {'features': [item]}
        result = self.service.search('Synthetic Civic')
        self.assertIn('Approximate street', result['results'][0]['precision'])
        self.assertFalse(result['results'][0]['address_level'])
        self.assertEqual(result['results'][0]['street_address'], '')

    def test_street_name_without_house_number_requests_street_layer_and_city_choices(self):
        self.payload = {'features': [street_feature(), street_feature(city='Albany', postcode='94706')]}
        result = self.service.search('example ave')
        params = parse_qs(urlparse(self.calls[0][0].full_url).query)
        self.assertEqual(params['layer'], ['street'])
        self.assertEqual(params['limit'], ['15'])
        self.assertEqual(result['query_type'], 'street')
        self.assertEqual([r['city'] for r in result['results']], ['Berkeley', 'Albany'])
        for row in result['results']:
            self.assertEqual(row['result_type'], 'street')
            self.assertFalse(row['address_level'])
            self.assertEqual(row['precision'], 'Approximate street location')
            self.assertTrue(row['display_name'].startswith('Example Avenue,'))

    def test_street_segments_dedupe_after_zip_filter_and_before_display_limit(self):
        self.payload = {'features': [street_feature(),
            *[street_feature(city='Vallejo', postcode='94590') for _ in range(3)],
            *[street_feature(city='Napa', postcode='94558') for _ in range(3)],
            street_feature(city='El Verano', postcode='95433'),
            street_feature(city='Albany', postcode='94707'),
            street_feature(city='Albany', postcode='94710', lat=37.9)]}
        rows = self.service.search('Example Ave', exact_street=True)['results']
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]['city'], 'Berkeley')
        self.assertIn('Albany', [r['city'] for r in rows])
        rows = self.service.search('Example Ave, Albany 94710', exact_street=True)['results']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['postcode'], '94710')
        self.assertEqual(rows[0]['lat'], 37.9)

    def test_full_city_qualifier_with_or_without_comma_and_suffix_alias(self):
        self.payload = {'features': [street_feature(), street_feature(city='Albany')]}
        for query in ('Example Avenue Berkeley', 'Example Av, Berkeley', 'Example Ave Berkeley California'):
            with self.subTest(query=query):
                rows = self.service.search(query, exact_street=True)['results']
                self.assertEqual([r['city'] for r in rows], ['Berkeley'])
        self.payload = {'features': [street_feature(city='South San Francisco')]}
        self.assertFalse(self.service.search('Example Ave, San Francisco', exact_street=True)['results'])

    def test_street_mode_rejects_house_poi_and_out_of_bounds_features(self):
        poi = street_feature()
        poi['properties'].update(type='house', street='Example Avenue', name='Synthetic Shop', osm_key='shop')
        self.payload = {'features': [feature(), poi, street_feature(lat=40.7, lng=-73.9)]}
        self.assertEqual(self.service.search('Example Ave')['results'], [])

    def test_street_cache_cannot_reuse_old_mixed_layer_house_results(self):
        self.service._cache['example ave'] = {'at': self.clock.at, 'results': [
            {'display_name': '100 Example Avenue, Berkeley, CA', 'address_level': True}]}
        self.payload = {'features': [street_feature()]}
        rows = self.service.search('Example Ave')['results']
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(rows[0]['result_type'], 'street')
        self.assertIn('street:example ave', self.service._cache)

    def test_local_street_fallback_uses_observed_point_and_removes_house_number(self):
        points = [(37.87, -122.27), (37.88, -122.28), (37.90, -122.29)]
        self.sales = [{'address': f'{100 + n * 100} Example Avenue, Berkeley, CA 94707',
                       'lat': lat, 'lng': lng} for n, (lat, lng) in enumerate(points)]
        self.fail = True
        result = self.service.search('Example Ave Berkeley 94707', exact_street=True)
        rows = result['results']
        self.assertEqual(result['message'], '')
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['lat'], row['lng']), points[1])
        self.assertEqual(row['display_name'], 'Example Avenue, Berkeley, CA 94707')
        self.assertEqual(row['location_basis'], 'nearby_sale')
        self.assertEqual(row['precision'], 'Approximate street location from nearby sale')
        self.assertEqual(row['local_sale_count'], 3)
        self.assertFalse(row['address_level'])
        self.assertEqual(row['street_address'], '')

    def test_street_suggestion_messages_distinguish_no_match_and_outage(self):
        self.payload = {'features': []}
        self.assertEqual(self.service.search('Example Ave')['message'],
                         'No matching street suggestions. Add a city or ZIP code.')
        self.fail = True
        self.assertEqual(self.service.search('Other Example Ave')['message'],
                         'Street suggestions are temporarily unavailable.')

    def test_mapped_street_wins_over_local_fallback_and_preserves_provider_city_order(self):
        self.sales = [{'address': f'{100 + n} Example Avenue, Albany, CA 94706', 'lat': 37.9, 'lng': -122.3}
                      for n in range(12)]
        self.payload = {'features': [street_feature(), street_feature(city='Albany', postcode='94706', lat=37.91)]}
        rows = self.service.search('Example Ave', exact_street=True)['results']
        self.assertEqual([row['city'] for row in rows], ['Berkeley', 'Albany'])
        self.assertEqual(rows[1]['lat'], 37.91)
        self.assertEqual(rows[1]['location_basis'], 'mapped_street')

    def test_numeric_street_modes_and_short_name(self):
        for query in ('3rd Ave', 'N 3rd Ave', 'Highway 1', 'Example Ave 94707'):
            self.assertTrue(subject.is_street_query(query), query)
        for query in ('100 3rd Ave', '100A Example St', '100-102 Example St'):
            self.assertFalse(subject.is_street_query(query), query)
        self.payload = {'features': [street_feature(name='A Street')]}
        self.assertEqual(self.service.search('A St', exact_street=True)['results'][0]['street_name'], 'A Street')

    def test_submission_requires_complete_street_but_predictions_allow_prefix(self):
        self.payload = {'features': [street_feature(name='Example Avenue Extension'), street_feature()]}
        rows = self.service.search('Example Ave')['results']
        self.assertEqual(rows[0]['street_name'], 'Example Avenue')
        rows = self.service.search('Example Ave', exact_street=True)['results']
        self.assertEqual([r['street_name'] for r in rows], ['Example Avenue'])
        self.assertFalse(self.service.search('Example', exact_street=True)['results'])

    def test_malformed_outside_and_nonfinite_results_are_rejected(self):
        outside = feature(geometry={'type': 'Point', 'coordinates': [-73.9, 40.7]})
        nonfinite = feature(geometry={'type': 'Point', 'coordinates': [-122.2, float('nan')]})
        foreign = feature()
        foreign['properties']['countrycode'] = 'DE'
        self.payload = {'features': [None, {}, outside, nonfinite, foreign, feature(), feature()]}
        result = self.service.search('1 Synthetic Civic')
        self.assertEqual(len(result['results']), 1)

    def test_oversized_or_changed_schema_fails_with_safe_fallback(self):
        self.payload = {'wrong': 'schema'}
        self.assertEqual(self.service.search('123 Main Street')['remote_status'], 'unavailable')
        self.payload = {'features': [], 'padding': 'x' * subject.MAX_RESPONSE_BYTES}
        self.assertEqual(self.service.search('123 Other Street')['remote_status'], 'unavailable')


class SuggestionsHTTPTests(unittest.TestCase):
    def test_suggest_route_accepts_homes_prefix_and_rejects_short_input(self):
        with tempfile.TemporaryDirectory() as folder:
            server = AtlasServer(('127.0.0.1', 0), data_path=Path(folder) / 'missing.json')
            server.suggestions = subject.AddressSuggestions(lambda: {'sales': []},
                opener=lambda *args, **kwargs: io.BytesIO(json.dumps({'features': [feature()]}).encode()))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path, expected in [('/homes/api/suggest?q=1%20Synthetic%20Civic', 200),
                                       ('/api/suggest?q=Oa', 400)]:
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                    connection.request('GET', path)
                    response = connection.getresponse()
                    payload = json.loads(response.read())
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertEqual(payload['results'][0]['source'], subject.PROVIDER)
                    connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == '__main__':
    unittest.main()
