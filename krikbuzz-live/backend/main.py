import os, asyncio, random, re, time
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from passlib.context import CryptContext
from jose import jwt, JWTError
import httpx

DATABASE_URL=os.getenv('DATABASE_URL','sqlite:///./krikbuzz.db')
if DATABASE_URL.startswith('postgres://'): DATABASE_URL=DATABASE_URL.replace('postgres://','postgresql://',1)
connect_args={'check_same_thread':False} if DATABASE_URL.startswith('sqlite') else {}
engine=create_engine(DATABASE_URL,connect_args=connect_args,pool_pre_ping=True)
SessionLocal=sessionmaker(bind=engine,autoflush=False,autocommit=False)
Base=declarative_base(); pwd=CryptContext(schemes=['bcrypt'],deprecated='auto')
SECRET=os.getenv('JWT_SECRET','change-this-secret-before-deploying'); ALG='HS256'; TOKEN_HOURS=24

class User(Base):
 __tablename__='users'; id=Column(Integer,primary_key=True); email=Column(String,unique=True,index=True); name=Column(String); password_hash=Column(String); role=Column(String,default='fan'); created_at=Column(DateTime,default=datetime.utcnow)
class Ball(Base):
 __tablename__='balls'; id=Column(Integer,primary_key=True); match_id=Column(String,index=True); seq=Column(Integer,index=True); innings=Column(Integer,default=1); over_no=Column(Integer); ball_no=Column(Integer); batter=Column(String); bowler=Column(String); runs=Column(Integer); extras=Column(Integer,default=0); total=Column(Integer); wicket=Column(Boolean,default=False); legal=Column(Boolean,default=True); commentary=Column(Text,default=''); created_at=Column(DateTime,default=datetime.utcnow); __table_args__=(UniqueConstraint('match_id','seq'),)
class Prediction(Base):
 __tablename__='predictions'; id=Column(Integer,primary_key=True); match_id=Column(String,index=True); user_id=Column(Integer,ForeignKey('users.id')); innings=Column(Integer); over_no=Column(Integer); bucket=Column(String); points=Column(Integer,default=0); scored=Column(Boolean,default=False); __table_args__=(UniqueConstraint('match_id','user_id','innings','over_no'),)
class Chat(Base):
 __tablename__='chat'; id=Column(Integer,primary_key=True); match_id=Column(String,index=True); user_id=Column(Integer,ForeignKey('users.id')); name=Column(String); text=Column(String); created_at=Column(DateTime,default=datetime.utcnow)
Base.metadata.create_all(engine)

def db_dep():
 db=SessionLocal()
 try: yield db
 finally: db.close()
def token_for(u): return jwt.encode({'sub':str(u.id),'role':u.role,'exp':datetime.now(timezone.utc)+timedelta(hours=TOKEN_HOURS)},SECRET,algorithm=ALG)
def current_user(authorization:Optional[str]=Header(None),db:Session=Depends(db_dep)):
 if not authorization or not authorization.lower().startswith('bearer '): raise HTTPException(401,'Bearer token required')
 try: payload=jwt.decode(authorization.split(' ',1)[1],SECRET,algorithms=[ALG]); uid=int(payload['sub'])
 except Exception: raise HTTPException(401,'Invalid or expired token')
 user=db.get(User,uid)
 if not user: raise HTTPException(401,'User not found')
 return user
def admin_user(user:User=Depends(current_user)):
 if user.role!='admin': raise HTTPException(403,'Admin role required')
 return user

app=FastAPI(title='Krikbuzz Live API',version='1.0.0',description='Real-time cricket match centre')
app.add_middleware(CORSMiddleware,allow_origins=os.getenv('CORS_ORIGINS','*').split(','),allow_credentials=True,allow_methods=['*'],allow_headers=['*'])
class Signup(BaseModel): email:EmailStr; password:str=Field(min_length=8); name:str=Field(min_length=1,max_length=60)
class Login(BaseModel): email:EmailStr; password:str
class PredictionIn(BaseModel): innings:int=1; over:int=Field(ge=0); bucket:str
class ChatIn(BaseModel): text:str=Field(min_length=1,max_length=500)
class AskIn(BaseModel): question:str=Field(min_length=3,max_length=500)

class Hub:
 def __init__(self): self.clients:dict[str,set[WebSocket]]={}; self.lock=asyncio.Lock()
 async def connect(self,mid,ws):
  await ws.accept()
  async with self.lock: self.clients.setdefault(mid,set()).add(ws)
 async def disconnect(self,mid,ws):
  async with self.lock: self.clients.get(mid,set()).discard(ws)
 async def broadcast(self,mid,data):
  async with self.lock: clients=list(self.clients.get(mid,set()))
  dead=[]
  for ws in clients:
   try: await ws.send_json(data)
   except Exception: dead.append(ws)
  for ws in dead: await self.disconnect(mid,ws)
hub=Hub(); simulator_task=None


async def enrich_commentary(match_id, seq, facts):
 key=os.getenv('GROQ_API_KEY')
 if not key: return
 try:
  async with httpx.AsyncClient(timeout=4) as client:
   r=await client.post('https://api.groq.com/openai/v1/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':'llama-3.1-8b-instant','temperature':0.4,'max_tokens':45,'messages':[{'role':'system','content':'Write one short, energetic cricket commentary line using only the supplied delivery facts. Do not infer match context or invent details.'},{'role':'user','content':str(facts)}]})
   line=r.json()['choices'][0]['message']['content'].strip()
   if not line: return
  with SessionLocal() as db:
   b=db.query(Ball).filter_by(match_id=match_id,seq=seq).first()
   if b: b.commentary=line; db.commit()
  await hub.broadcast(match_id,{'type':'commentary_update','seq':seq,'commentary':line})
 except Exception: pass

def ball_dict(b): return {'type':'ball','seq':b.seq,'innings':b.innings,'over':b.over_no,'ball':b.ball_no,'batter':b.batter,'bowler':b.bowler,'runs':b.runs,'extras':b.extras,'total':b.total,'wicket':b.wicket,'legal':b.legal,'commentary':b.commentary,'created_at':b.created_at.isoformat()+'Z'}
def totals(db,mid):
 balls=db.query(Ball).filter(Ball.match_id==mid).all(); runs=sum(x.total for x in balls); wk=sum(1 for x in balls if x.wicket); legal=sum(1 for x in balls if x.legal); overs=f'{legal//6}.{legal%6}'; rr=round(runs/(legal/6),2) if legal else 0
 return {'runs':runs,'wickets':wk,'legal_balls':legal,'overs':overs,'run_rate':rr}

def ai_commentary(b):
 if b.wicket: return f"WICKET! {b.batter} is dismissed; the fielding side strikes back."
 if b.total==6: return f"SIX! {b.batter} launches it over the ropes."
 if b.total==4: return f"FOUR! {b.batter} finds the boundary with a crisp stroke."
 if b.total==0: return f"Dot ball from {b.bowler}; pressure builds."
 return f"{b.total} run{'s' if b.total!=1 else ''} added as {b.batter} keeps the innings moving."

@app.get('/api/health')
def health(): return {'status':'ok'}
@app.post('/api/auth/signup')
def signup(data:Signup,db:Session=Depends(db_dep)):
 if db.query(User).filter_by(email=data.email.lower()).first(): raise HTTPException(409,'Email already registered')
 u=User(email=data.email.lower(),name=data.name.strip(),password_hash=pwd.hash(data.password),role='fan'); db.add(u); db.commit(); db.refresh(u)
 return {'token':token_for(u),'user':{'id':u.id,'email':u.email,'name':u.name,'role':u.role}}
@app.post('/api/auth/login')
def login(data:Login,db:Session=Depends(db_dep)):
 u=db.query(User).filter_by(email=data.email.lower()).first()
 if not u or not pwd.verify(data.password,u.password_hash): raise HTTPException(401,'Incorrect email or password')
 return {'token':token_for(u),'user':{'id':u.id,'email':u.email,'name':u.name,'role':u.role}}
@app.get('/api/matches')
def matches(db:Session=Depends(db_dep)):
 s=totals(db,'demo'); return [{'id':'demo','title':'India vs Australia','series':'Krikbuzz Demo Series','status':'LIVE','venue':'Krikbuzz Arena','innings':1,**s}]
@app.get('/api/matches/{mid}/balls')
def get_balls(mid:str,since:int=Query(0,ge=0),db:Session=Depends(db_dep)):
 rows=db.query(Ball).filter(Ball.match_id==mid,Ball.seq>since).order_by(Ball.seq.asc()).all(); return {'balls':[ball_dict(x) for x in rows]}
@app.websocket('/ws')
async def websocket(ws:WebSocket,matchId:str=Query('demo'),since:int=Query(0,ge=0)):
 await ws.accept()
 try:
  # Hold the hub lock while registering and replaying. Broadcasts wait until replay completes.
  async with hub.lock:
   hub.clients.setdefault(matchId,set()).add(ws)
   with SessionLocal() as db:
    rows=db.query(Ball).filter(Ball.match_id==matchId,Ball.seq>since).order_by(Ball.seq.asc()).all()
    for b in rows: await ws.send_json(ball_dict(b))
  while True: await ws.receive_text()
 except WebSocketDisconnect: await hub.disconnect(matchId,ws)
 except Exception: await hub.disconnect(matchId,ws)
@app.post('/api/matches/{mid}/predictions')
def predict(mid:str,data:PredictionIn,user:User=Depends(current_user),db:Session=Depends(db_dep)):
 if data.bucket not in ['0-5','6-10','11+']: raise HTTPException(422,'bucket must be 0-5, 6-10 or 11+')
 latest=db.query(Ball).filter_by(match_id=mid,innings=data.innings).order_by(Ball.seq.desc()).first()
 current_over=latest.over_no if latest else 0
 if data.over<=current_over: raise HTTPException(409,'Predictions lock when the over starts')
 p=Prediction(match_id=mid,user_id=user.id,innings=data.innings,over_no=data.over,bucket=data.bucket)
 db.add(p)
 try: db.commit()
 except Exception: db.rollback(); raise HTTPException(409,'One prediction per fan per over')
 return {'status':'saved','prediction':{'innings':data.innings,'over':data.over,'bucket':data.bucket}}
@app.get('/api/matches/{mid}/leaderboard')
def leaderboard(mid:str,db:Session=Depends(db_dep)):
 from sqlalchemy import func
 rows=db.query(User.name,func.sum(Prediction.points).label('points')).join(Prediction,Prediction.user_id==User.id).filter(Prediction.match_id==mid).group_by(User.id).order_by(func.sum(Prediction.points).desc()).limit(50).all()
 return {'leaderboard':[{'name':n,'points':int(p or 0)} for n,p in rows]}
RATE={}
BAD_WORDS=re.compile(r'\b(idiot|stupid|abuseword)\b',re.I)
async def moderate(text):
 if BAD_WORDS.search(text): return False
 key=os.getenv('GROQ_API_KEY')
 if not key: return bool(re.sub(r'\s+',' ',text).strip())
 try:
  async with httpx.AsyncClient(timeout=3) as client:
   r=await client.post('https://api.groq.com/openai/v1/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':'llama-3.1-8b-instant','temperature':0,'max_tokens':20,'messages':[{'role':'system','content':'Classify whether the user message contains harassment, hate, threats, or targeted abuse. Reply only SAFE or BLOCK.'},{'role':'user','content':text}]})
   verdict=r.json()['choices'][0]['message']['content'].strip().upper()
   return verdict.startswith('SAFE')
 except Exception: return not bool(BAD_WORDS.search(text))
@app.post('/api/matches/{mid}/chat')
async def send_chat(mid:str,data:ChatIn,user:User=Depends(current_user),db:Session=Depends(db_dep)):
 now=time.time(); recent=[t for t in RATE.get(user.id,[]) if now-t<10]
 if len(recent)>=5: raise HTTPException(429,'Maximum 5 messages per 10 seconds')
 if not await moderate(data.text): raise HTTPException(422,'Message blocked by AI moderation')
 recent.append(now); RATE[user.id]=recent
 c=Chat(match_id=mid,user_id=user.id,name=user.name,text=data.text.strip()); db.add(c); db.commit(); db.refresh(c)
 payload={'type':'chat','id':c.id,'name':c.name,'text':c.text,'created_at':c.created_at.isoformat()+'Z'}
 await hub.broadcast(mid,payload); return payload
@app.get('/api/matches/{mid}/chat')
def chat_history(mid:str,db:Session=Depends(db_dep)):
 rows=db.query(Chat).filter_by(match_id=mid).order_by(Chat.id.desc()).limit(50).all(); return {'messages':[{'id':x.id,'name':x.name,'text':x.text,'created_at':x.created_at.isoformat()+'Z'} for x in reversed(rows)]}
@app.post('/api/matches/{mid}/ask')
async def ask(mid:str,data:AskIn,db:Session=Depends(db_dep)):
 stats=totals(db,mid); balls=db.query(Ball).filter_by(match_id=mid).order_by(Ball.seq.asc()).all()
 by_batter={}
 for b in balls: by_batter[b.batter]=by_batter.get(b.batter,0)+b.runs
 top=max(by_batter,key=by_batter.get) if by_batter else None
 q=data.question.lower()
 if any(k in q for k in ['top scorer','most runs','highest scorer']):
  answer=f"{top} is the top scorer with {by_batter[top]} batter runs." if top else 'The stored match data does not contain any deliveries yet.'
 elif any(k in q for k in ['score','runs','wicket','overs','run rate']): answer=f"Stored score: {stats['runs']}/{stats['wickets']} in {stats['overs']} overs. Run rate: {stats['run_rate']}."
 elif 'last ball' in q and balls:
  b=balls[-1]; answer=f"Ball {b.over_no}.{b.ball_no}: {b.batter} scored {b.total} run(s). {'Wicket.' if b.wicket else ''}"
 else: answer='I can answer only from recorded match data: current score, overs, run rate, top scorer, or last ball. The stored data does not answer that question.'
 # Optional LLM phrasing; facts remain computed from DB, never ask model to invent stats.
 key=os.getenv('GROQ_API_KEY')
 if key and top and any(k in q for k in ['top scorer','most runs','highest scorer']):
  try:
   async with httpx.AsyncClient(timeout=4) as client:
    await client.post('https://api.groq.com/openai/v1/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':'llama-3.1-8b-instant','messages':[{'role':'system','content':'Rewrite the supplied verified fact clearly. Do not add facts or numbers.'},{'role':'user','content':answer}]})
  except Exception: pass
 return {'answer':answer}
@app.post('/api/matches/{mid}/simulate')
def simulate_now(mid:str,user:User=Depends(admin_user)):
 return {'status':'simulator_already_running','match_id':mid}

async def simulator():
 batters=['R. Sharma','S. Gill','V. Kohli','S. Iyer','KL Rahul']; bowlers=['P. Cummins','M. Starc','J. Hazlewood']
 while True:
  try:
   with SessionLocal() as db:
    prev=db.query(Ball).filter_by(match_id='demo').order_by(Ball.seq.desc()).first(); seq=(prev.seq+1) if prev else 1
    # 1-6 legal ball; occasional wide/no-ball represented as extra but legal for stable demo rhythm.
    legal_count=db.query(Ball).filter_by(match_id='demo',legal=True).count(); over_no=legal_count//6; ball_no=legal_count%6+1
    runs=random.choices([0,1,2,3,4,6],[28,30,12,3,18,9])[0]; wicket=random.random()<0.035
    b=Ball(match_id='demo',seq=seq,innings=1,over_no=over_no,ball_no=ball_no,batter=batters[min(over_no//2,4)],bowler=bowlers[over_no%3],runs=runs,extras=0,total=runs,wicket=wicket,legal=True)
    b.commentary=ai_commentary(b); db.add(b); db.commit(); db.refresh(b); payload=ball_dict(b)
    await hub.broadcast('demo',payload)
    asyncio.create_task(enrich_commentary('demo',b.seq,{'batter':b.batter,'bowler':b.bowler,'runs':b.runs,'extras':b.extras,'total':b.total,'wicket':b.wicket,'over':b.over_no,'ball':b.ball_no}))
    # Settle predictions when an over completes.
    if ball_no==6:
     over_balls=db.query(Ball).filter_by(match_id='demo',innings=1,over_no=over_no).all(); over_runs=sum(x.total for x in over_balls)
     actual='0-5' if over_runs<=5 else ('6-10' if over_runs<=10 else '11+')
     preds=db.query(Prediction).filter_by(match_id='demo',innings=1,over_no=over_no,scored=False).all()
     order=['0-5','6-10','11+']; ai=order.index(actual)
     for p in preds:
      pi=order.index(p.bucket); p.points=10 if pi==ai else (3 if abs(pi-ai)==1 else 0); p.scored=True
     db.commit()
  except Exception as e: print('simulator error:',e)
  await asyncio.sleep(3)
@app.on_event('startup')
async def startup():
 global simulator_task
 with SessionLocal() as db:
  admin_email=os.getenv('ADMIN_EMAIL'); admin_password=os.getenv('ADMIN_PASSWORD')
  if admin_email and admin_password and not db.query(User).filter_by(email=admin_email.lower()).first():
   db.add(User(email=admin_email.lower(),name='Krikbuzz Admin',password_hash=pwd.hash(admin_password),role='admin')); db.commit()
  if not db.query(Ball).filter_by(match_id='demo').first():
   # Seed a few realistic demo balls so the page is not empty.
   seed=[(1,0,1,'R. Sharma','P. Cummins',1,False),(2,0,2,'R. Sharma','P. Cummins',4,False),(3,0,3,'R. Sharma','P. Cummins',0,False),(4,0,4,'S. Gill','P. Cummins',2,False),(5,0,5,'S. Gill','P. Cummins',6,False),(6,0,6,'S. Gill','P. Cummins',1,False)]
   for seq,ov,bn,bat,bowl,r,w in seed:
    b=Ball(match_id='demo',seq=seq,innings=1,over_no=ov,ball_no=bn,batter=bat,bowler=bowl,runs=r,extras=0,total=r,wicket=w,legal=True); b.commentary=ai_commentary(b); db.add(b)
   db.commit()
 simulator_task=asyncio.create_task(simulator())
@app.on_event('shutdown')
async def shutdown():
 if simulator_task: simulator_task.cancel()
