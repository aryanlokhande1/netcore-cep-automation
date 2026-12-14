"""Popup-only transition dismissal: what counts as a possible write, and why a dismissal is left unconfirmed.

Live 8eb941c2 stopped as an uncertain write in Audience with no recorded reason; live d3a1fc29 then recorded it: one
Fetch POST and one XHR POST after the popup (an open list picker) was closed by its backdrop. The rule stays strict;
the settle check now names its failed predicates and the request types and methods it saw."""
from modules.rcs.tools import CampaignTools


def requests_for(*events):
    monitor, requests = CampaignTools.passive_click_monitor()
    for kind, method in events:
        monitor.observer({'method': 'Network.requestWillBeSent',
                          'params': {'type': kind, 'request': {'method': method, 'url': 'https://x.invalid/secret'}}})
    return monitor, requests


def settled(count=0, banner=0):
    return {'popup': {'count': count}, 'rcs_update_banner': {'count': banner}}


def attached(monitor):
    monitor.active_sessions.add('session')
    return monitor


def test_only_static_safe_reads_are_not_writes_and_no_address_is_kept():
    monitor, requests = requests_for(('Image', 'GET'), ('Script', 'GET'), ('Stylesheet', 'HEAD'))
    assert not any(row['write'] for row in requests)
    assert all(set(row) == {'type', 'method', 'write'} for row in requests)
    assert CampaignTools.popup_settle_failures(settled(), requests, attached(monitor)) == []
    assert CampaignTools.request_summary(requests) == ['Image:GETx1', 'Script:GETx1', 'Stylesheet:HEADx1']


def test_application_requests_stay_possible_writes_even_as_get():
    for kind in ('XHR', 'Fetch', 'Document'):
        monitor, requests = requests_for((kind, 'GET'))
        assert CampaignTools.popup_settle_failures(settled(), requests, attached(monitor)) == [
            'no_possible_write_request'], kind


def test_any_unsafe_method_or_navigation_still_leaves_the_dismissal_unconfirmed():
    for kind, method in (('XHR', 'POST'), ('Fetch', 'PUT'), ('Fetch', 'PATCH'), ('XHR', 'DELETE'),
                         ('Other', 'UNKNOWN'), ('Document', 'GET'), ('Ping', 'POST')):
        monitor, requests = requests_for(('Image', 'GET'), (kind, method))
        assert CampaignTools.popup_settle_failures(settled(), requests, attached(monitor)) == [
            'no_possible_write_request'], (kind, method)


def test_missing_method_is_a_possible_write():
    monitor, requests = CampaignTools.passive_click_monitor()
    monitor.observer({'method': 'Network.requestWillBeSent', 'params': {'type': 'XHR', 'request': {}}})
    assert requests[0]['write'] is True


def test_monitor_and_popup_state_are_each_named():
    monitor, requests = requests_for()
    assert CampaignTools.popup_settle_failures(settled(1, 1), requests, monitor) == [
        'popup_closed', 'update_banner_closed', 'request_monitor_attached']
    monitor.failure = RuntimeError('transport lost')
    assert 'request_monitor_healthy' in CampaignTools.popup_settle_failures(settled(), requests, attached(monitor))
