import os
import sys
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from auth_service.main import create_app

# 본 DB(neuroknot)를 쓰면 지문 588편이 TRUNCATE 로 날아간다. 반드시 테스트 전용 DB 를 쓴다.
TEST_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://neuroknot:neuroknot_dev@localhost:5433/neuroknot_test",
)

TABLES = "users, sessions, resets, owned, rewards, equipped, preferences, study_days"


@contextmanager
def raw():
    """테스트가 DB 를 직접 들여다보거나 값을 심을 때 쓴다."""
    with psycopg.connect(TEST_URL) as conn:
        with conn.cursor() as cur:
            yield cur


@pytest.fixture
def setup():
    mail=[]
    # SQLite 때는 tmp_path 가 테스트마다 새 폴더라 저절로 격리됐다.
    # PostgreSQL 은 DB 하나를 같이 쓰므로 테스트를 시작할 때마다 비운다.
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {TABLES}")
    api=create_app(TEST_URL,lambda email,token:mail.append((email,token)))
    return TestClient(api),mail,api

def signup(c,email='User@example.com',password='a'):
    return c.post('/auth/signup',json={'email':email,'password':password})
def test_duplicate_and_password_policy(setup):
    c,_,_=setup
    assert signup(c).status_code==201
    assert signup(c,' USER@example.com ').status_code==409
    assert signup(c,'second@example.com','한').status_code==201
    assert signup(c,'third@example.com','').status_code==422
    assert c.post('/auth/login',json={'email':'user@example.com','password':'a'}).status_code==200
    assert c.post('/auth/login',json={'email':'user@example.com','password':'wrong'}).status_code==401

def test_reset_single_use_and_session_revocation(setup):
    c,mail,_=setup
    token=signup(c).json()['token'];headers={'Authorization':'Bearer '+token}
    assert c.post('/auth/forgot-password',json={'email':'user@example.com'}).status_code==200
    code=mail[0][1]
    assert c.post('/auth/reset-password',json={'token':code,'password':'b'}).status_code==200
    assert c.post('/auth/reset-password',json={'token':code,'password':'c'}).status_code==400
    assert c.get('/auth/me',headers=headers).status_code==401
    assert c.post('/auth/login',json={'email':'user@example.com','password':'b'}).status_code==200

def test_wardrobe_purchase_owned_and_insufficient(setup):
    c,_,_=setup
    token=signup(c).json()['token'];h={'Authorization':'Bearer '+token}
    assert c.get('/wardrobe').status_code==401
    def equip(item):return c.post('/wardrobe/equip',json={'item_id':item},headers=h)
    assert equip('top-1').json()['coins']==220
    assert equip('top-1').json()['coins']==220
    assert equip('top-10').status_code==409
    assert equip('glasses-3').json()['coins']==0
    assert c.post('/wardrobe/unequip',json={'category':'top'},headers=h).json()['coins']==0
    assert equip('missing').status_code==404
    signup(c,'other@example.com')
    assert c.get('/wardrobe',headers=h).json()['user']['coins']==0

def test_persistence_and_hashed_storage(setup,tmp_path):
    c,_,_=setup
    token=signup(c).json()['token']
    with raw() as db:
        stored=db.execute('SELECT password FROM users').fetchone()[0]
        assert stored!='a'
        assert db.execute('SELECT token FROM sessions').fetchone()[0]!=token
    reopened=TestClient(create_app(TEST_URL))
    assert reopened.get('/auth/me',headers={'Authorization':'Bearer '+token}).status_code==200
    assert reopened.post('/auth/logout',headers={'Authorization':'Bearer '+token}).status_code==200
    assert reopened.get('/auth/me',headers={'Authorization':'Bearer '+token}).status_code==401

def test_catalog_slots_and_prices(setup):
    c,_,_=setup
    h={'Authorization':'Bearer '+signup(c).json()['token']}
    items=c.get('/wardrobe',headers=h).json()['items']
    assert len(items)==22
    assert len({i['id'] for i in items})==22
    assert all(i['id']!='top-4' for i in items)
    for category,count in {'wig':5,'glasses':5,'scarf':3,'top':9}.items():
        prices=[i['price'] for i in items if i['category']==category]
        assert len(prices)==count
        assert prices==sorted(set(prices))
    for item in ('wig-1','glasses-1','scarf-1'):
        assert c.post('/wardrobe/equip',json={'item_id':item},headers=h).status_code==200
    u=c.get('/auth/me',headers=h).json()
    assert u['coins']==60
    assert u['equipped']=={'wig':'wig-1','glasses':'glasses-1','scarf':'scarf-1'}
    u=c.post('/wardrobe/unequip',json={'category':'glasses'},headers=h).json()
    assert u['equipped']=={'wig':'wig-1','scarf':'scarf-1'}
    assert 'glasses-1' in u['owned']

def test_retired_hoodie_is_hidden_and_cannot_be_purchased(setup,tmp_path):
    c,_,_=setup
    h={'Authorization':'Bearer '+signup(c).json()['token']}
    with raw() as db:
        db.execute('INSERT INTO owned VALUES(%s,%s)',('user@example.com','top-4'))
        db.execute('INSERT INTO equipped VALUES(%s,%s,%s)',('user@example.com','top','top-4'))
        db.execute('UPDATE users SET outfit=%s',('top-4',))
    user=c.get('/auth/me',headers=h).json()
    assert user['outfit']=='classic'
    assert user['equipped']=={}
    assert 'top-4' not in user['owned']
    assert c.post('/wardrobe/equip',json={'item_id':'top-4'},headers=h).status_code==404
    assert c.post('/wardrobe/equip-set',json={'item_ids':['top-4']},headers=h).status_code==422
    assert c.get('/auth/me',headers=h).json()['coins']==300
    with raw() as db:
        assert db.execute('SELECT item FROM owned').fetchone()[0]=='top-4'

def test_expired_reset_and_resend_limit(setup,tmp_path):
    c,mail,_=setup
    signup(c)
    assert c.post('/auth/forgot-password',json={'email':'user@example.com'}).status_code==200
    assert c.post('/auth/forgot-password',json={'email':'user@example.com'}).status_code==429
    with raw() as db: db.execute('UPDATE resets SET expires=0')
    assert c.post('/auth/reset-password',json={'token':mail[0][1],'password':'b'}).status_code==400
    assert c.post('/auth/login',json={'email':'user@example.com','password':'a'}).status_code==200

def test_outfit_set_is_atomic_and_charges_only_unowned(setup):
    c,_,_=setup
    h={'Authorization':'Bearer '+signup(c).json()['token']}
    def wear(ids):return c.post('/wardrobe/equip-set',json={'item_ids':ids},headers=h)
    assert wear(['wig-1','glasses-1','scarf-1','top-1']).status_code==409
    u=c.get('/auth/me',headers=h).json()
    assert u['coins']==300 and u['equipped']=={}
    assert wear(['wig-1','glasses-1','scarf-1']).json()['coins']==60
    assert wear(['wig-1','glasses-1','scarf-1']).json()['coins']==60
    assert wear(['wig-1','wig-2']).status_code==422
    assert wear(['not-real']).status_code==422
    assert wear([]).status_code==422
    assert c.get('/auth/me',headers=h).json()['coins']==60

def test_preferences_survive_login_and_keep_account_isolation(setup,tmp_path):
    c,_,_=setup
    a=signup(c).json()
    h={'Authorization':'Bearer '+a['token']}
    assert a['user']['profile'] is None
    profile={'categories':['comp_tech','human_phil'],'level':'cruising','goal':'habit','daily_questions':2,'feedback':'detailed'}
    assert c.post('/profile',json=profile,headers=h).json()['profile']==profile
    assert c.post('/profile/study-complete',json={},headers=h).status_code==200
    user=c.get('/auth/me',headers=h).json()
    assert len(user['study_days'])==1
    assert user['study_done_on']==user['study_days'][0]
    c.post('/profile/study-complete',json={},headers=h)
    assert len(c.get('/auth/me',headers=h).json()['study_days'])==1
    assert c.post('/auth/login',json={'email':'user@example.com','password':'a'}).json()['user']['profile']==profile
    reopened=TestClient(create_app(TEST_URL))
    assert reopened.get('/auth/me',headers=h).json()['profile']==profile
    other=signup(c,'other@example.com').json()
    assert other['user']['profile'] is None and other['user']['study_days']==[]
    assert c.post('/profile',json={**profile,'daily_questions':4},headers=h).status_code==422
    assert c.post('/profile',json={**profile,'categories':['unknown']},headers=h).status_code==422
    assert c.get('/auth/me',headers=h).json()['profile']==profile

def test_old_time_goal_migrates_without_repeating_onboarding(setup,tmp_path):
    import json
    c,_,_=setup
    h={'Authorization':'Bearer '+signup(c).json()['token']}
    profile={'categories':['comp_tech'],'level':'cruising','goal':'habit','daily_minutes':10,'feedback':'brief'}
    with raw() as db:
        db.execute('INSERT INTO preferences(email,payload,study_done_on) VALUES(%s,%s,%s)',('user@example.com',json.dumps(profile),'2026-12-01'))
    reopened=TestClient(create_app(TEST_URL))
    user=reopened.get('/auth/me',headers=h).json()
    assert user['profile']['daily_questions']==2
    assert 'daily_minutes' not in user['profile']
    assert user['profile']['categories']==['comp_tech']
    assert user['study_done_on']=='2026-12-01'
    for count in (1,2,3):
        result=reopened.post('/profile',json={**user['profile'],'daily_questions':count},headers=h)
        assert result.status_code==200 and result.json()['profile']['daily_questions']==count
    assert reopened.post('/profile',json={**user['profile'],'daily_questions':0},headers=h).status_code==422
