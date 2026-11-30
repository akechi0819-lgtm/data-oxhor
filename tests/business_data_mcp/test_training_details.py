from __future__ import annotations

import csv
import io
import json

import duckdb
import pytest

from business_data_mcp.query import BusinessDataQuery
from data_platform.query.evidence import file_ref
from data_platform.query.service import QueryError
from tests.test_sql_release_query import RELEASE, _build_release


@pytest.fixture
def detail_worker(tmp_path):
    release, warehouse = _build_release(tmp_path, enhanced=True)
    with duckdb.connect(str(warehouse)) as db:
        db.execute("""CREATE TABLE core.training_heads_attributed (
            period_id VARCHAR, unit_id VARCHAR, acquisition_scope VARCHAR, comparison VARCHAR,
            event_date DATE, student_id VARCHAR, class_code VARCHAR, registration_count BIGINT,
            value DECIMAL(18,2), included BOOLEAN, source_row_number BIGINT, team_id VARCHAR,
            business_group VARCHAR, school_name VARCHAR, school_attribute VARCHAR,
            first_channel VARCHAR, second_channel VARCHAR, campaign_name VARCHAR, fact_id VARCHAR)
        """)
        rows = [
            ('2026-11','university','被动','actual','2026-11-01','s1','c1',1,100,True,1,'t1','g1','school','大学*','市场活动','线下校代','campaign'),
            ('2026-11','university','被动','actual','2026-11-02','s1','c1',0,-10,False,2,'t1','g1','school','大学*','市场活动','线下校代','campaign'),
            ('2026-11','university','被动','actual','2026-11-03','s2','c2',0,20,False,3,'t2','g2','other','本地大学','渠道合作','合作','other campaign'),
            ('2026-11','university','主动','actual','2026-11-03','s3','c3',1,500,True,4,'t','g','x','大学*','x','x','x'),
            ('2026-11','total','被动','actual','2026-11-03','s4','c4',1,600,True,5,'t','g','x','大学*','x','x','x'),
            ('2026-11','university','被动','prior','2026-11-03','s5','c5',1,700,True,6,'t','g','x','大学*','x','x','x'),
            ('2026-10','university','被动','actual','2026-10-03','s6','c6',1,800,True,7,'t','g','x','大学*','x','x','x'),
            ('2026-11','online_scope','被动','actual','2026-11-01','o1','c1',1,50,True,8,'online_platform','g','x','x','x','x','x'),
            ('2026-11','online_scope','被动','actual','2026-11-02','o2','c2',1,30,True,9,'online_private','g','x','x','x','x','x'),
            ('2026-11','online_platform','被动','actual','2026-11-01','o1','c1',1,50,True,10,'online_platform','g','x','x','x','x','x'),
            ('2026-11','online_private','被动','actual','2026-11-02','o2','c2',1,30,True,11,'online_private','g','x','x','x','x','x'),
            ('2026-11','online_scope','被动','prior','2025-11-01','p1','c1',1,25,True,12,'online_platform','g','x','x','x','x','x'),
        ]
        db.executemany('INSERT INTO core.training_heads_attributed VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', [row + (str(row[10]),) for row in rows])
        db.execute("INSERT INTO business.team_metrics VALUES ('2026-11','heads',1,'training','university','被动',1,100,'available'), ('2026-11','cash',110,'training','university','被动',700,100,'available'), ('2026-11','heads',2,'training','online_scope','被动',1,100,'available'), ('2026-11','cash',80,'training','online_scope','被动',25,100,'available')")
    library = release / 'library'
    candidate_path = library / 'candidate.json'
    candidate = json.loads(candidate_path.read_text())
    candidate['semantic_relations'].append('core.training_heads_attributed')
    candidate['database'] = file_ref(warehouse, library, 'application/vnd.duckdb')
    candidate_path.write_text(json.dumps(candidate, ensure_ascii=False))
    manifest_path = library / 'release.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['candidate'] = file_ref(candidate_path, library, 'application/json')
    manifest['candidate_sha256'] = manifest['candidate']['sha256']
    manifest['database_sha256'] = candidate['database']['sha256']
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False))
    current = tmp_path / 'current'
    current.symlink_to(release, target_is_directory=True)
    return BusinessDataQuery(current, tmp_path / 'results')


def test_university_detail_matches_published_totals_and_export(detail_worker):
    worker = detail_worker
    result = worker.read_dashboard_data('training_signing_details', RELEASE, {'period_id': '2026-11', 'unit_id': 'university', 'acquisition_scope': '被动'}, page_size=2)
    rows = result['rows'] + worker.read_page(result['result_id'], offset=2, limit=2)['rows']
    records = [dict(zip(result['columns'], row)) for row in rows]
    assert result['columns'] == ['period_id', 'unit_id', 'acquisition_scope', 'comparison', 'event_date', 'student_id', 'class_code', 'registration_count', 'reported_cash', 'counts_as_head', 'source_row_number', 'team_id', 'business_group', 'school_name', 'school_attribute', 'first_channel', 'second_channel', 'campaign_name']
    assert [r['source_row_number'] for r in records] == [1, 2, 3]
    assert [r['counts_as_head'] for r in records] == [True, False, False]
    assert records[0]['school_name'] == 'school' and records[0]['campaign_name'] == 'campaign'
    totals = worker.read_dashboard_data('team_metrics', RELEASE, {'period_id': '2026-11', 'business_line': 'training', 'unit_id': 'university', 'acquisition_scope': '被动', 'metric': ['heads', 'cash']})
    values = {r['metric']: r['actual'] for r in (dict(zip(totals['columns'], row)) for row in totals['rows'])}
    assert sum(r['counts_as_head'] for r in records) == values['heads'] == 1
    assert sum(float(r['reported_cash']) for r in records) == float(values['cash']) == 110
    exported = worker.export_csv(result['result_id'])
    csv_rows = list(csv.reader(io.StringIO(exported['csv_text'])))
    assert exported['complete'] and csv_rows[0] == result['columns'] and len(csv_rows) == 4


def test_online_scope_and_prior_match_published_totals(detail_worker):
    filters = {'period_id': '2026-11', 'unit_id': 'online_scope', 'acquisition_scope': '被动'}
    totals = detail_worker.read_dashboard_data('team_metrics', RELEASE, {**filters, 'business_line': 'training', 'metric': ['heads', 'cash']})
    by_metric = {r['metric']: r for r in (dict(zip(totals['columns'], row)) for row in totals['rows'])}
    for comparison, expected_sources in [('actual', [8, 9]), ('prior', [12])]:
        result = detail_worker.read_dashboard_data('training_signing_details', RELEASE, {**filters, 'comparison': comparison})
        records = [dict(zip(result['columns'], row)) for row in result['rows']]
        assert [r['source_row_number'] for r in records] == expected_sources
        assert sum(r['counts_as_head'] for r in records) == by_metric['heads'][comparison]
        assert sum(float(r['reported_cash']) for r in records) == float(by_metric['cash'][comparison])
    for unit, source in [('online_platform', 10), ('online_private', 11)]:
        result = detail_worker.read_dashboard_data('training_signing_details', RELEASE, {**filters, 'unit_id': unit})
        assert [dict(zip(result['columns'], row))['source_row_number'] for row in result['rows']] == [source]


@pytest.mark.parametrize('filters', [
    {}, {'period_id': '2026-11'},
    {'period_id': ['2026-11'], 'unit_id': 'university', 'acquisition_scope': '被动'},
    {'period_id': '*', 'unit_id': 'university', 'acquisition_scope': '被动'},
    {'period_id': '2026-11', 'unit_id': ['university'], 'acquisition_scope': '被动'},
    {'period_id': '2026-11', 'unit_id': 'university', 'acquisition_scope': '*'},
    {'period_id': '2026-11', 'unit_id': 'university', 'acquisition_scope': '被动', 'comparison': 'target'},
])
def test_training_detail_requires_scalar_filters(detail_worker, filters):
    with pytest.raises(QueryError):
        detail_worker.read_dashboard_data('training_signing_details', RELEASE, filters)


def test_university_detail_requires_advertised_semantic_relation(detail_worker):
    library = detail_worker.current_path.resolve() / 'library'
    candidate_path = library / 'candidate.json'
    candidate = json.loads(candidate_path.read_text())
    candidate['semantic_relations'].remove('core.training_heads_attributed')
    candidate_path.write_text(json.dumps(candidate, ensure_ascii=False))
    manifest_path = library / 'release.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['candidate'] = file_ref(candidate_path, library, 'application/json')
    manifest['candidate_sha256'] = manifest['candidate']['sha256']
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False))
    assert 'training_signing_details' not in detail_worker.describe()['dashboard_datasets']
    with pytest.raises(RuntimeError) as exc:
        detail_worker.read_dashboard_data('training_signing_details', RELEASE, {'period_id': '2026-11', 'unit_id': 'university', 'acquisition_scope': '被动'})
    assert exc.value.code == 'TABLE_NOT_FOUND'
