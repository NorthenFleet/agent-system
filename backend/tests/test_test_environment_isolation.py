"""Subprocess probes exercise real collection setup before application imports."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

BACKEND = Path(__file__).resolve().parents[1]


def probe(tmp_path, extra=None):
    sentinel = tmp_path / 'production.db'
    with sqlite3.connect(sentinel) as conn:
        conn.execute('CREATE TABLE marker(value TEXT)')
        conn.execute("INSERT INTO marker VALUES ('untouched')")
    before = hashlib.sha256(sentinel.read_bytes()).hexdigest()
    env = dict(os.environ)
    env.update({'DATABASE_URL': 'sqlite:///' + str(sentinel),
                'UNIFIED_DATABASE_PATH': str(sentinel)})
    env.update(extra or {})
    program = '''
import importlib.abc,json,os,runpy,sys
original=os.environ['DATABASE_URL']
class Watch(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname in {'models.v2_models','database','main','main_slim_v2'}:
   assert os.environ['DATABASE_URL'] != original, 'isolation must precede database/application import'
  if fullname in {'main','main_slim_v2'}:
   raise AssertionError('application must be lazy during collection')
sys.meta_path.insert(0,Watch())
runpy.run_path('tests/conftest.py')
from unified_data_manager import UNIFIED_DB_PATH
print('PROBE='+json.dumps({'database':os.environ['DATABASE_URL'],
                         'unified':UNIFIED_DB_PATH,
                         'runtime':os.environ['WORK_RUN_DATABASE_URL']}))
'''
    result = subprocess.run([sys.executable, '-c', program], cwd=BACKEND,
                            env=env, capture_output=True, text=True, timeout=30)
    assert hashlib.sha256(sentinel.read_bytes()).hexdigest() == before
    return result


def test_db_configuration_precedes_application_import(tmp_path):
    result = probe(tmp_path)
    assert result.returncode == 0, result.stderr
    data = json.loads(next(s[6:] for s in result.stdout.splitlines() if s.startswith('PROBE=')))
    assert str(tmp_path / 'production.db') not in data['database']
    assert data['unified'] != str(tmp_path / 'production.db')
    assert data['runtime'].startswith('sqlite:///')


def test_collection_never_writes_production_sentinels(tmp_path):
    result = probe(tmp_path)
    assert result.returncode == 0, result.stderr


def test_non_test_postgresql_target_rejected_before_import(tmp_path):
    result = probe(tmp_path, {'COMMAND_CENTER_POSTGRES_TEST_URL':
                            'postgresql+psycopg2://never-connect.invalid/team_dashboard'})
    assert result.returncode != 0
    assert 'explicit disposable PostgreSQL test database' in result.stderr
    assert 'never-connect.invalid' not in result.stderr


def test_query_cannot_redirect_test_database_before_import(tmp_path):
    result = probe(tmp_path, {'COMMAND_CENTER_POSTGRES_TEST_URL':
        'postgresql+psycopg2://nobody@never-connect.invalid/disposable_test?dbname=production'})
    assert result.returncode != 0
    assert 'explicit disposable PostgreSQL test database' in result.stderr
    assert 'never-connect.invalid' not in result.stderr


def test_valid_disposable_postgresql_target_is_accepted_without_connecting():
    from testing_support import validate_postgresql_test_url
    parsed = validate_postgresql_test_url(
        'postgresql+psycopg2://nobody@never-connect.invalid/or01_test?connect_timeout=3', 'TEST_URL')
    assert parsed.database == 'or01_test'
