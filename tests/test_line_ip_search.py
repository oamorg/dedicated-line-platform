"""Synthetic IP filtering checks; never load a deployment database."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.main as api
from app.auth import get_current_user


@pytest.fixture
def client():
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})

    @event.listens_for(engine, 'connect')
    def json_compat(connection, _):
        # SQLite JSON_EXTRACT already unquotes scalars; MySQL is exercised in mysql_smoke.py.
        connection.create_function('JSON_UNQUOTE', 1, lambda value: value)

    with engine.begin() as conn:
        conn.execute(text('''CREATE TABLE customer_line_records (
            id INTEGER PRIMARY KEY, source_type TEXT, product_type TEXT, area TEXT,
            customer_name TEXT, product_number TEXT, service_status TEXT, open_time TEXT,
            line_name TEXT, order_no TEXT, client_room_address TEXT, raw_data TEXT)'''))
        for ident, source, raw in [
            (1, '互联网专线', {'用户地址': '192.0.2.10,2001:DB8:1::10/64', '网关地址': '192.0.2.9'}),
            (2, 'IPVPN专线', {'自带客户端互联IP': '198.51.100.210/29|198.51.100.214/29',
                             '自带局端互联IP': '198.51.100.209/29'}),
            (3, '传输专线', {'备注': '192.0.2.10', '用户地址': None}),
            (4, '商务快线', {}),
            (5, '多媒体语音专线', {'用户地址': '203.0.113.15', '网关地址': '203.0.113.14'}),
        ]:
            conn.execute(text('''INSERT INTO customer_line_records VALUES
                (:id,:source,'synthetic','sample','Synthetic customer',:number,'active',
                 '2026-01-01','Synthetic line',:order_no,'Synthetic room',:raw)'''),
                {'id': ident, 'source': source, 'number': f'DEMO-{ident}', 'order_no': f'ORDER-{ident}',
                 'raw': json.dumps(raw, ensure_ascii=False)})

    def database():
        with Session(engine) as session:
            yield session

    api.app.dependency_overrides.clear()
    api.app.dependency_overrides[api.get_db] = database
    api.app.dependency_overrides[get_current_user] = lambda: {'id': 1, 'permissions': ['data.query', 'data.export']}
    try:
        with TestClient(api.app) as client:
            yield client
    finally:
        api.app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.parametrize('field', ['ip_address', 'keyword'])
@pytest.mark.parametrize('address,expected', [
    ('192.0.2.10', ['DEMO-1']), ('192.0.2.9', ['DEMO-1']),
    ('198.51.100.210', ['DEMO-2']), ('198.51.100.214', ['DEMO-2']),
    ('198.51.100.209/29', ['DEMO-2']), ('198.51.100.', ['DEMO-2']),
    ('2001:db8:1::10', ['DEMO-1']), ('2001:DB8:1::10/64', ['DEMO-1']),
    ('203.0.113.15', ['DEMO-5']), ('203.0.113.14', ['DEMO-5']),
    ('203.0.113.99', []), ("' OR 1=1 --", []),
])
def test_ip_search_and_export_use_same_filter(client, field, address, expected):
    params = {field: address}
    search = client.get('/api/lines/search', params=params)
    export = client.get('/api/lines/export', params=params)
    assert search.status_code == export.status_code == 200
    assert search.json()['total'] == export.json()['count'] == len(expected)
    assert [row['product_number'] for row in search.json()['items']] == expected
    assert [row['产品号码'] for row in export.json()['items']] == expected


def test_combined_filters_pagination_and_empty_input(client):
    assert client.get('/api/lines/search', params={'ip_address': '   '}).json()['total'] == 5
    assert client.get('/api/lines/search', params={'ip_address': ' 192.0.2.10 '}).json()['total'] == 1
    assert client.get('/api/lines/search', params={'ip_address': '192.0.2.10', 'source_type': 'IPVPN专线'}).json()['total'] == 0
    assert client.get('/api/lines/search', params={'ip_address': '192.0.2.10', 'keyword': 'ORDER-2'}).json()['total'] == 0
    assert client.get('/api/lines/search', params={'ip_address': '192.0.2.10', 'keyword': 'ORDER-1'}).json()['total'] == 1
    page = client.get('/api/lines/search', params={'ip_address': '192.0.2.10', 'page': 2, 'size': 1}).json()
    assert page['total'] == 1 and page['items'] == []


@pytest.mark.parametrize('value', ['%', '_', '!', 'Synthetic room', 'null'])
def test_ip_filter_is_literal_and_not_room_or_other_raw_data(client, value):
    assert client.get('/api/lines/search', params={'ip_address': value}).json()['total'] == 0


@pytest.mark.parametrize('keyword,expected', [('ORDER-2', 1), ('DEMO-5', 1), ('Synthetic customer', 5),
                                              ('Synthetic line', 5), ('Synthetic room', 5)])
def test_original_keyword_fields_are_preserved(client, keyword, expected):
    assert client.get('/api/lines/search', params={'keyword': keyword}).json()['total'] == expected


def test_ip_limits_permissions_and_legacy_status(client):
    for route in ['search', 'export']:
        assert client.get('/api/lines/'+route, params={'ip_address': 'x'*129}).status_code == 422
    assert client.get('/api/lines/search', params={'service_status': 'inactive'}).json()['total'] == 0
    api.app.dependency_overrides[get_current_user] = lambda: {'id': 1, 'permissions': ['data.query']}
    assert client.get('/api/lines/export', params={'ip_address': '192.0.2.10'}).status_code == 403
    api.app.dependency_overrides.pop(get_current_user)
    assert client.get('/api/lines/search', params={'ip_address': '192.0.2.10'}).status_code == 401


def test_form_replaces_status_without_changing_other_modules():
    html = (Path(__file__).resolve().parents[1]/'web/index.html').read_text()
    form = html.split('id="lineFilterForm"', 1)[1].split('</form>', 1)[0]
    assert 'name="ip_address"' in form and 'IP 地址' in form
    assert 'name="service_status"' not in form
    assert '客户名/订单号/地址/IP等' in form
