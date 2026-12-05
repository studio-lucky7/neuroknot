"""Email identity and wardrobe API. Run from backend: uvicorn auth_service.main:app."""
from contextlib import contextmanager
import hashlib
import hmac
import os
import secrets
import smtplib
import sqlite3
import time
import threading
from collections import defaultdict
from fastapi.responses import JSONResponse
from email.message import EmailMessage
from pathlib import Path
import json
import ssl
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Literal
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

LEGACY_CATALOG = [
    {"id": "classic", "name": "기본 너트", "price": 0},
    {"id": "scholar", "name": "독서 조끼", "price": 100},
    {"id": "explorer", "name": "탐험가 재킷", "price": 200},
    {"id": "cozy", "name": "포근한 니트", "price": 300},
]
load_dotenv(Path(__file__).resolve().parents[1] / '.env')
CATALOG_PATH = Path(__file__).with_name('catalog.json')
CATALOG = json.loads(CATALOG_PATH.read_text()) if CATALOG_PATH.exists() else LEGACY_CATALOG
RETIRED_ITEMS = {'top-4'}

def create_app(db_path=None, send_reset=None):
    database = Path(db_path or os.getenv("AUTH_DB_PATH", str(Path(__file__).resolve().parents[1] / ".local/identity.sqlite3")))
    database.parent.mkdir(parents=True, exist_ok=True)
    @contextmanager
    def db():
        conn = sqlite3.connect(database, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY, password TEXT NOT NULL, coins INTEGER NOT NULL DEFAULT 300, outfit TEXT NOT NULL DEFAULT 'classic');
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, email TEXT NOT NULL, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS resets(token TEXT PRIMARY KEY, email TEXT NOT NULL, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS owned(email TEXT NOT NULL, item TEXT NOT NULL, PRIMARY KEY(email,item));
        CREATE TABLE IF NOT EXISTS rewards(email TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(email,day));
        CREATE TABLE IF NOT EXISTS equipped(email TEXT NOT NULL, category TEXT NOT NULL, item TEXT NOT NULL, PRIMARY KEY(email,category));
        CREATE TABLE IF NOT EXISTS preferences(email TEXT PRIMARY KEY, payload TEXT, study_done_on TEXT);
        CREATE TABLE IF NOT EXISTS study_days(email TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(email,day));
        """)
        # Preserve completed onboarding when moving the daily goal from time to question count.
        for row in c.execute('SELECT email,payload FROM preferences WHERE payload IS NOT NULL').fetchall():
            profile=json.loads(row['payload'])
            if 'daily_minutes' in profile:
                minutes=profile.pop('daily_minutes')
                profile.setdefault('daily_questions',{5:1,10:2,15:3}.get(minutes,1))
                c.execute('UPDATE preferences SET payload=? WHERE email=?',(json.dumps(profile),row['email']))
    api = FastAPI(title="NeuroKnot 계정·옷장 API")
    api.add_middleware(CORSMiddleware, allow_origins=os.getenv("AUTH_ORIGINS", "http://localhost:8081,http://localhost:19006").split(","), allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])
    buckets = defaultdict(list)
    throttle_lock = threading.Lock()
    @api.middleware('http')
    async def throttle(request, call_next):
        if request.url.path.startswith('/auth/') and request.method == 'POST':
            key = request.client.host if request.client else 'unknown'
            now = time.monotonic()
            with throttle_lock:
                # Bound memory and slow repeated password guesses; production can use a shared store.
                for old in list(buckets):
                    buckets[old] = [t for t in buckets[old] if now-t < 60]
                    if not buckets[old]: del buckets[old]
                if len(buckets[key]) >= 30:
                    return JSONResponse(status_code=429, content={'detail':'잠시 후 다시 시도해 주세요.'}, headers={'Retry-After':'60'})
                buckets[key].append(now)
        return await call_next(request)
    def identity(authorization):
        token = (authorization or "").removeprefix("Bearer ")
        with db() as c:
            row=c.execute("SELECT email FROM sessions WHERE token=? AND expires>?", (digest(token),time.time())).fetchone()
        if row is None: raise HTTPException(401, "다시 로그인해 주세요.")
        return row['email']
    def snapshot(email):
        with db() as c:
            u=dict(c.execute("SELECT email,coins,outfit FROM users WHERE email=?",(email,)).fetchone())
            u['owned']=['classic']+[r['item'] for r in c.execute("SELECT item FROM owned WHERE email=?",(email,)) if r['item'] not in RETIRED_ITEMS]
            u['equipped']={r['category']:r['item'] for r in c.execute('SELECT category,item FROM equipped WHERE email=?',(email,)) if r['item'] not in RETIRED_ITEMS}
            if u['outfit'] in RETIRED_ITEMS: u['outfit']='classic'
            preferences=c.execute('SELECT payload,study_done_on FROM preferences WHERE email=?',(email,)).fetchone()
            u['profile']=json.loads(preferences['payload']) if preferences and preferences['payload'] else None
            u['study_done_on']=preferences['study_done_on'] if preferences else None
            u['study_days']=[r['day'] for r in c.execute('SELECT day FROM study_days WHERE email=? ORDER BY day',(email,))]
        return u
    def issue(email):
        token=secrets.token_urlsafe(32)
        with db() as c: c.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token),email,time.time()+86400*7))
        return {"token":token,"user":snapshot(email)}
    @api.post('/auth/signup', status_code=201)
    def signup(body: Credentials):
        try:
            with db() as c: c.execute("INSERT INTO users(email,password) VALUES(?,?)",(body.email,hash_password(body.password)))
        except sqlite3.IntegrityError:
            raise HTTPException(409, {"code":"email_exists","message":"이미 가입된 이메일입니다."})
        return issue(body.email)
    @api.post('/auth/login')
    def login(body: Credentials):
        with db() as c: row=c.execute("SELECT password FROM users WHERE email=?",(body.email,)).fetchone()
        # Do password work even for absent users.
        stored=row['password'] if row else hash_password('unused')
        if not check_password(body.password,stored) or not row: raise HTTPException(401,"이메일 또는 비밀번호를 확인해 주세요.")
        return issue(body.email)
    @api.get('/auth/me')
    def me(authorization: str | None=Header(default=None)):
        return snapshot(identity(authorization))
    @api.post('/auth/logout')
    def logout(authorization: str | None=Header(default=None)):
        with db() as c: c.execute("DELETE FROM sessions WHERE token=?",(digest((authorization or '').removeprefix('Bearer ')),))
        return {"ok":True}
    @api.post('/profile')
    def save_profile(body: Preferences, authorization: str | None=Header(default=None)):
        email=identity(authorization)
        with db() as c:
            c.execute('INSERT INTO preferences(email,payload) VALUES(?,?) ON CONFLICT(email) DO UPDATE SET payload=excluded.payload',(email,body.model_dump_json()))
        return snapshot(email)
    @api.post('/profile/study-complete')
    def study_complete(authorization: str | None=Header(default=None)):
        email=identity(authorization)
        day=datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        with db() as c:
            c.execute('INSERT INTO preferences(email,study_done_on) VALUES(?,?) ON CONFLICT(email) DO UPDATE SET study_done_on=excluded.study_done_on',(email,day))
            c.execute('INSERT OR IGNORE INTO study_days(email,day) VALUES(?,?)',(email,day))
        return snapshot(email)
    @api.post('/auth/forgot-password')
    def forgot(body: Email):
        with db() as c: exists=c.execute("SELECT 1 FROM users WHERE email=?",(body.email,)).fetchone()
        if exists:
            with db() as c:
                recent=c.execute('SELECT 1 FROM resets WHERE email=? AND expires>?',(body.email,time.time()+540)).fetchone()
            if recent: raise HTTPException(429,'재발송은 60초 후에 가능해요.')
            token=secrets.token_urlsafe(32)
            if send_reset: send_reset(body.email,token)
            else:
                try: deliver_reset(body.email,token)
                except (smtplib.SMTPException,OSError):
                    raise HTTPException(503,'메일 발송이 지연되고 있어요. 잠시 후 다시 시도해 주세요.') from None
            with db() as c:
                c.execute("DELETE FROM resets WHERE email=?",(body.email,))
                c.execute("INSERT INTO resets VALUES(?,?,?)",(digest(token),body.email,time.time()+600))
        return {"message":"가입된 이메일이라면 재설정 코드를 보냈습니다.", "expires_in":600}
    @api.post('/auth/reset-password')
    def reset(body: Reset):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("SELECT email FROM resets WHERE token=? AND expires>?",(digest(body.token),time.time())).fetchone()
            if not row: raise HTTPException(400,"코드가 만료되었거나 올바르지 않습니다.")
            c.execute("UPDATE users SET password=? WHERE email=?",(hash_password(body.password),row['email']))
            c.execute("DELETE FROM resets WHERE email=?",(row['email'],))
            c.execute("DELETE FROM sessions WHERE email=?",(row['email'],))
        return {"ok":True}
    @api.get('/wardrobe')
    def wardrobe(authorization: str | None=Header(default=None)):
        return {"user":snapshot(identity(authorization)),"items":CATALOG}
    @api.post('/wardrobe/equip')
    def equip(body: Item, authorization: str | None=Header(default=None)):
        email=identity(authorization)
        item=next((i for i in CATALOG if i['id']==body.item_id),None)
        if not item: raise HTTPException(404,"없는 의상입니다.")
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            owned=body.item_id=='classic' or c.execute("SELECT 1 FROM owned WHERE email=? AND item=?",(email,body.item_id)).fetchone()
            if not owned:
                changed=c.execute("UPDATE users SET coins=coins-? WHERE email=? AND coins>=?",(item['price'],email,item['price'])).rowcount
                if not changed: raise HTTPException(409,"코인이 부족합니다.")
                c.execute("INSERT INTO owned VALUES(?,?)",(email,body.item_id))
            c.execute("UPDATE users SET outfit=? WHERE email=?",(body.item_id,email))
            if 'category' in item:
                c.execute('INSERT INTO equipped VALUES(?,?,?) ON CONFLICT(email,category) DO UPDATE SET item=excluded.item',(email,item['category'],body.item_id))
        return snapshot(email)
    @api.post('/wardrobe/unequip')
    def unequip(body: Category, authorization: str | None=Header(default=None)):
        email=identity(authorization)
        if body.category not in ('wig','glasses','scarf','top'):
            raise HTTPException(422,'없는 부위입니다.')
        with db() as c:
            c.execute('DELETE FROM equipped WHERE email=? AND category=?',(email,body.category))
        return snapshot(email)
    @api.post('/wardrobe/equip-set')
    def equip_set(body: OutfitSet, authorization: str | None=Header(default=None)):
        email=identity(authorization)
        selected=[next((i for i in CATALOG if i['id']==item_id),None) for item_id in body.item_ids]
        if not selected or len(selected)>4 or any(i is None for i in selected):
            raise HTTPException(422,'착용할 아이템을 확인해 주세요.')
        if len({i['category'] for i in selected})!=len(selected):
            raise HTTPException(422,'한 부위에는 하나의 아이템만 선택할 수 있어요.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            owned={r['item'] for r in c.execute('SELECT item FROM owned WHERE email=?',(email,))}
            total=sum(i['price'] for i in selected if i['id'] not in owned)
            if not c.execute('UPDATE users SET coins=coins-? WHERE email=? AND coins>=?',(total,email,total)).rowcount:
                raise HTTPException(409,'코인이 부족합니다.')
            for item in selected:
                c.execute('INSERT OR IGNORE INTO owned VALUES(?,?)',(email,item['id']))
                c.execute('INSERT INTO equipped VALUES(?,?,?) ON CONFLICT(email,category) DO UPDATE SET item=excluded.item',(email,item['category'],item['id']))
        return snapshot(email)
    return api

class Email(BaseModel):
    email: str
    @field_validator('email')
    @classmethod
    def normalize(cls,v):
        v=v.strip().lower()
        if len(v)>254 or v.count('@')!=1 or not all(v.split('@')) or any(ch.isspace() for ch in v) or '.' not in v.split('@')[1]:
            raise ValueError('이메일 형식을 확인해 주세요.')
        return v
class Credentials(Email):
    password: str
    @field_validator('password')
    @classmethod
    def nonempty(cls,v):
        if not v: raise ValueError('비밀번호를 입력해 주세요.')
        return v
class Reset(BaseModel):
    token: str
    password: str
    _nonempty=field_validator('password')(Credentials.nonempty.__func__)
class Item(BaseModel):
    item_id: str
class Category(BaseModel):
    category: str
class OutfitSet(BaseModel):
    item_ids: list[str]
class Preferences(BaseModel):
    categories: list[str] = Field(min_length=1,max_length=3)
    level: Literal['warming_up','cruising','high_speed','autonomous']
    goal: Literal['habit','understanding','knowledge','focus']
    daily_questions: Literal[1,2,3]
    feedback: Literal['brief','detailed']
    @field_validator('categories')
    @classmethod
    def validate_categories(cls,values):
        allowed={'comp_tech','natural_sci','applied_eng','econ_mgmt','soc_politic','human_phil','visual_art','fash_style','lit_culture'}
        if len(set(values))!=len(values) or not set(values)<=allowed:
            raise ValueError('관심 분야를 확인해 주세요.')
        return values

def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def hash_password(password):
    salt=secrets.token_bytes(16)
    key=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)
    return salt.hex()+':'+key.hex()
def check_password(password,stored):
    salt,key=stored.split(':')
    return hmac.compare_digest(hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex(),key)
def deliver_reset(email,token):
    if os.getenv('AUTH_DEV_OUTBOX')=='1':
        out=Path(__file__).resolve().parents[1] / '.local/reset-outbox';out.mkdir(parents=True,exist_ok=True)
        path=out/(digest(email)+'.txt');path.write_text(token);path.chmod(0o600)
        return
    host=os.getenv('SMTP_HOST')
    if not host: raise HTTPException(503,'이메일 발송 설정이 필요합니다.')
    message=EmailMessage();message['Subject']='뉴로넛 비밀번호 재설정';message['From']=os.environ['SMTP_FROM'];message['To']=email
    message.set_content('10분 안에 앱의 재설정 코드 칸에 아래 코드를 입력하세요.\n'+token)
    with smtplib.SMTP(host,int(os.getenv('SMTP_PORT','587')),timeout=10) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        if os.getenv('SMTP_USER'): smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
        smtp.send_message(message)
app=create_app()
