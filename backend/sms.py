#!/usr/bin/python3
import base64, hashlib, ipaddress, json, os, re, secrets, socket, sqlite3, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from contextlib import contextmanager
DATA=Path('/var/lib/asterisk/db')
DB=DATA/'panel-sms.sqlite3'
CFG=DATA/'panel-sms-config.json'
AMI_UP=False
CFG_LOCK=threading.RLock()
BARK_WORK_LOCK=threading.Lock()
BARK_LIMIT=10
VALIDITY_MINUTES=1440
BARK_MAX_ATTEMPTS=5

@contextmanager
def connect():
 c=sqlite3.connect(DB,timeout=15);c.row_factory=sqlite3.Row
 try:
  with c:yield c
 finally:c.close()

def config():
 with CFG_LOCK:
  value=json.loads(CFG.read_text())
 if not isinstance(value,dict):raise ValueError('短信配置格式不正确')
 return value

def _bark_url(value):
 if not isinstance(value,str):raise ValueError('Bark 链接格式不正确')
 url=value.strip()
 if not url or len(url)>512 or any(x.isspace() or ord(x)<32 or ord(x)==127 for x in url) or '#' in url or '\\' in url:
  raise ValueError('Bark 链接需为不含空白的 HTTP/HTTPS 地址，最长 512 个字符')
 try:
  parts=urllib.parse.urlsplit(url)
  port=parts.port
  host=parts.hostname
  if parts.scheme.lower() not in ('http','https') or not host or parts.username is not None or parts.password is not None or not parts.path.strip('/'):
   raise ValueError()
  if port is not None and not 1<=port<=65535:raise ValueError()
  if ':' in host:
   host='['+str(ipaddress.IPv6Address(host))+']'
  else:
   host=host.encode('idna').decode('ascii').lower()
   if not re.fullmatch(r'[a-z0-9.-]+',host) or host.startswith('.') or '..' in host:raise ValueError()
  if port is not None and not (parts.scheme.lower()=='http' and port==80 or parts.scheme.lower()=='https' and port==443):host+=':'+str(port)
  path=urllib.parse.quote(parts.path.rstrip('/'),safe="/:@-._~!$&'()*+,;=%")
  query=urllib.parse.quote(parts.query,safe="/:?@-._~!$&'()*+,;=%")
  url=urllib.parse.urlunsplit((parts.scheme.lower(),host,path,query,''))
  if len(url)>512:raise ValueError()
 except (ValueError,UnicodeError):
  raise ValueError('Bark 链接格式不正确，请填写包含设备 Key 的 HTTP/HTTPS 地址') from None
 return url

def _clean_targets(values):
 if not isinstance(values,list) or len(values)>BARK_LIMIT:raise ValueError('最多可配置 10 个 Bark 地址')
 targets=[];seen=set()
 for index,value in enumerate(values):
  if not isinstance(value,dict):raise ValueError('Bark 配置格式不正确')
  url=_bark_url(value.get('url'))
  name=value.get('name','').strip() if isinstance(value.get('name',''),str) else None
  if name is None or len(name)>40 or any(ord(x)<32 or ord(x)==127 for x in name):raise ValueError('Bark 名称最长 40 个字符，不能包含控制字符')
  enabled=value.get('enabled',True)
  if not isinstance(enabled,bool):raise ValueError('Bark 启用状态不正确')
  if url in seen:raise ValueError('请勿重复填写同一个 Bark 地址')
  seen.add(url)
  targets.append({'id':hashlib.sha256(url.encode()).hexdigest()[:32],'name':name or 'Bark '+str(index+1),'url':url,'enabled':enabled})
 return targets

def _targets(cfg=None):
 cfg=config() if cfg is None else cfg
 if 'bark_targets' in cfg:return _clean_targets(cfg['bark_targets'])
 legacy=cfg.get('bark_url','')
 return _clean_targets([{'name':'Bark 1','url':legacy,'enabled':True}]) if legacy else []

def bark_settings():return {'targets':_targets(),'limit':BARK_LIMIT}

def save_bark_settings(value):
 if not isinstance(value,dict) or 'targets' not in value:raise ValueError('Bark 配置格式不正确')
 targets=_clean_targets(value['targets'])
 with CFG_LOCK:
  cfg=config();cfg['bark_targets']=targets;cfg.pop('bark_url',None)
  tmp=CFG.with_name(CFG.name+'.'+secrets.token_hex(8)+'.tmp')
  try:
   with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as f:
    json.dump(cfg,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
   os.replace(tmp,CFG)
  finally:
   if tmp.exists():tmp.unlink()
 return {'targets':targets,'limit':BARK_LIMIT}

def _active_targets():return [x for x in _targets() if x['enabled']]

def _snapshot_bark(c,message_id,targets,attempts=0,next_try=0):
 if not c.execute('INSERT OR IGNORE INTO bark_batches(message_id) VALUES(?)',(message_id,)).rowcount:return False
 c.executemany('INSERT INTO bark_deliveries(message_id,target_id,target_name,status,attempts,next_try) VALUES(?,?,?,?,?,?)',[(message_id,t['id'],t['name'],'pending',min(attempts,BARK_MAX_ATTEMPTS-1),next_try) for t in targets])
 return True

def _summarize_bark(c,message_id):
 rows=c.execute('SELECT status,attempts,next_try FROM bark_deliveries WHERE message_id=?',(message_id,)).fetchall()
 total=len(rows);sent=sum(x['status']=='sent' for x in rows);pending=sum(x['status']=='pending' for x in rows);failed=sum(x['status']=='failed' for x in rows);cancelled=sum(x['status']=='cancelled' for x in rows)
 if not total:
  state='disabled';detail='未启用 Bark 推送；短信已保存在收件箱'
 elif sent==total:
  state='sent';detail='Bark 已推送 '+str(sent)+'/'+str(total)+' 个地址'
 else:
  state='partial' if sent else ('pending' if pending else ('failed' if failed else 'disabled'))
  parts=['Bark 已推送 '+str(sent)+'/'+str(total)+' 个地址']
  if pending:parts.append(str(pending)+' 个等待重试')
  if failed:parts.append(str(failed)+' 个推送失败')
  if cancelled:parts.append(str(cancelled)+' 个已取消（地址已删除或停用）')
  detail='，'.join(parts)+'；短信已保存在收件箱'
 attempts=max((x['attempts'] for x in rows),default=0)
 next_try=min((x['next_try'] for x in rows if x['status']=='pending'),default=0)
 c.execute('UPDATE messages SET bark_status=?,detail=?,attempts=?,next_try=? WHERE id=? AND direction="in"',(state,detail,attempts,next_try,message_id))

def _prepare_bark(c,targets):
 # Existing single-target pending messages get a one-time snapshot. Historical
 # successful/failed records and snapshots without targets are never backfilled.
 legacy=c.execute('SELECT id,attempts,next_try FROM messages WHERE direction="in" AND bark_status="pending" AND NOT EXISTS(SELECT 1 FROM bark_batches WHERE message_id=messages.id)').fetchall()
 affected=set()
 for row in legacy:
  if _snapshot_bark(c,row['id'],targets,row['attempts'],row['next_try']):affected.add(row['id'])
 active={t['id'] for t in targets}
 for row in c.execute('SELECT message_id,target_id FROM bark_deliveries WHERE status="pending"').fetchall():
  if row['target_id'] not in active:
   c.execute('UPDATE bark_deliveries SET status="cancelled" WHERE message_id=? AND target_id=? AND status="pending"',(row['message_id'],row['target_id']));affected.add(row['message_id'])
 for ident in affected:_summarize_bark(c,ident)

def init():
 DATA.mkdir(parents=True,exist_ok=True)
 with connect() as c:
  c.execute('PRAGMA journal_mode=WAL')
  c.execute('CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, direction TEXT, number TEXT, body TEXT, created REAL, status TEXT, detail TEXT DEFAULT "", source_ts TEXT DEFAULT "", bark_status TEXT DEFAULT "", attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0)')
  # the modem a message was received on or sent from; rows from before several modems were supported belong to the first one
  if 'device' not in [r[1] for r in c.execute('PRAGMA table_info(messages)')]:
   c.execute("ALTER TABLE messages ADD COLUMN device TEXT NOT NULL DEFAULT 'quectel0'")
  c.execute('CREATE TABLE IF NOT EXISTS bark_batches(message_id TEXT PRIMARY KEY)')
  c.execute('CREATE TABLE IF NOT EXISTS bark_deliveries(message_id TEXT NOT NULL,target_id TEXT NOT NULL,target_name TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,next_try REAL NOT NULL DEFAULT 0,PRIMARY KEY(message_id,target_id))')
  c.execute('CREATE INDEX IF NOT EXISTS bark_due ON bark_deliveries(status,next_try)')
  _prepare_bark(c,_active_targets())
 os.chmod(DB,0o600)

def rows():
 with connect() as c:return [dict(r) for r in c.execute('SELECT * FROM messages ORDER BY created DESC LIMIT 200')]
def health():
 count=len(_active_targets())
 return {'connected':AMI_UP,'bark_configured':bool(count),'bark_count':count}

DEVICE=re.compile(r'quectel[0-9]')
SEND_LOCKS={'quectel%d'%i:threading.Lock() for i in range(10)}
def incoming(number,body,source_ts='',device='quectel0'):
 targets=_active_targets()
 with connect() as c:
  # Suppress only modem rereads of the same timestamped message.
  if source_ts:c.execute('BEGIN IMMEDIATE')
  old=c.execute('SELECT id FROM messages WHERE direction="in" AND number=? AND body=? AND source_ts=? AND device=? AND created>?',(number,body,source_ts,device,time.time()-86400)).fetchone() if source_ts else None
  if old:return old[0]
  ident=secrets.token_hex(16)
  c.execute('INSERT INTO messages(id,direction,number,body,created,status,source_ts,bark_status,device) VALUES(?,?,?,?,?,?,?,?,?)',(ident,'in',number,body,time.time(),'received',source_ts,'pending',device))
  _snapshot_bark(c,ident,targets);_summarize_bark(c,ident)
 return ident

class _NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None

CODE_HINT=re.compile(r'验证码|校验码|动态码|动态密码|确认码|授权码|verification|passcode|\bcode\b|\bOTP\b',re.I)
CODE_DIGITS=re.compile(r'(?<![0-9A-Za-z.,/:-])[0-9]{4,8}(?![0-9A-Za-z/:-]|[.,][0-9])')

def extract_code(body):
 # Verification code in a message: the 4-8 digit number nearest to a code keyword (after it first, else before it).
 if not isinstance(body,str):return None
 numbers=[(m.start(),m.end(),m.group()) for m in CODE_DIGITS.finditer(body)]
 for hint in CODE_HINT.finditer(body):
  after=[n for n in numbers if 0<=n[0]-hint.end()<=30]
  if after:return after[0][2]
  before=[n for n in numbers if 0<=hint.start()-n[1]<=30]
  if before:return before[-1][2]
 return None

def _post_bark(url,title,body,copy=None,group='EC20短信'):
 fields={'title':title,'body':body,'group':group,'isArchive':1}
 if copy:fields['copy']=copy
 payload=json.dumps(fields,ensure_ascii=False).encode()
 req=urllib.request.Request(url,data=payload,headers={'Content-Type':'application/json'})
 opener=urllib.request.build_opener(_NoRedirect())
 with opener.open(req,timeout=12) as r:
  data=json.loads(r.read(65536))
  if data.get('code')!=200:raise RuntimeError('Bark 返回失败')
 return True

def _test_target(target,title,body):
 result={'id':target['id'],'name':target['name'],'ok':False,'error':''}
 try:_post_bark(target['url'],title,body);result['ok']=True
 except Exception:result['error']='推送失败，请检查 Bark 链接或网络'
 return result

def _test_targets(targets,title,body):
 if not targets:raise ValueError('没有已启用的 Bark 地址，请先保存并启用一个地址')
 with ThreadPoolExecutor(max_workers=4) as pool:
  results=list(pool.map(lambda t:_test_target(t,title,body),targets))
 return {'results':results,'sent':sum(x['ok'] for x in results),'failed':sum(not x['ok'] for x in results)}

def test_bark(value=None):
 if value is None:value={}
 if not isinstance(value,dict):raise ValueError('Bark 测试参数不正确')
 targets=_active_targets();ident=value.get('id')
 if ident is not None:
  if not isinstance(ident,str):raise ValueError('Bark 地址不存在或未启用')
  targets=[x for x in targets if x['id']==ident]
  if not targets:raise ValueError('Bark 地址不存在或未启用')
 return _test_targets(targets,'EC20 短信推送测试','Bark 通知已连接。这是一条测试通知。')

def bark(title,body):
 result=_test_targets(_active_targets(),title,body)
 if result['failed']:raise RuntimeError('部分 Bark 地址推送失败')
 return True

def _line(device):
 # ' · 模组 2' when the gateway has more than one modem, so a notification tells which SIM it is about
 try:
  import modems
  return ' · '+modems.label(device) if modems.multiple() else ''
 except Exception:return ''

def _deliver_bark(row):
 # Resolve only the original URL-derived target id. Editing an address never
 # forwards an older queued message to its replacement.
 target=next((x for x in _active_targets() if x['id']==row['target_id']),None)
 if target is None:return 'cancelled'
 code=extract_code(row['body'])
 try:_post_bark(target['url'],'收到短信 · '+row['number']+_line(row['device']),row['body'],**({'copy':code} if code else {}));return 'sent'
 except Exception:return 'failed'

def process_bark_once(now=None):
 if not BARK_WORK_LOCK.acquire(blocking=False):return 0
 try:
  now=time.time() if now is None else now
  with connect() as c:
   _prepare_bark(c,_active_targets())
   due=c.execute('SELECT d.*,m.number,m.body,m.device FROM bark_deliveries d JOIN messages m ON m.id=d.message_id WHERE d.status="pending" AND d.next_try<=? ORDER BY m.created,d.target_id LIMIT 16',(now,)).fetchall()
  if not due:return 0
  with ThreadPoolExecutor(max_workers=4) as pool:
   futures={pool.submit(_deliver_bark,row):row for row in due}
   for future in as_completed(futures):
    row=futures[future];result=future.result()
    attempts=row['attempts']+(result!='cancelled')
    state='pending' if result=='failed' and attempts<BARK_MAX_ATTEMPTS else result
    next_try=now+min(900,30*2**row['attempts']) if state=='pending' else 0
    with connect() as c:
     c.execute('UPDATE bark_deliveries SET status=?,attempts=?,next_try=? WHERE message_id=? AND target_id=? AND status="pending"',(state,attempts,next_try,row['message_id'],row['target_id']))
     _summarize_bark(c,row['message_id'])
  return len(due)
 finally:BARK_WORK_LOCK.release()

def worker():
 while True:
  try:process_bark_once()
  except Exception:pass
  time.sleep(2)

class AMI:
 def __init__(self,events=False):
  cfg=config();self.sock=socket.create_connection(('127.0.0.1',5038),timeout=5);self.file=self.sock.makefile('rb')
  self.file.readline()
  self.write({'Action':'Login','Username':cfg['ami_user'],'Secret':cfg['ami_secret'],'Events':'on' if events else 'off'})
  if self.read().get('Response')!='Success':self.close();raise RuntimeError('短信控制服务认证失败')
 def write(self,fields):
  for k,v in fields.items():
   if '\r' in str(v) or '\n' in str(v):raise ValueError('非法控制字段')
  self.sock.sendall(('\r\n'.join(k+': '+str(v) for k,v in fields.items())+'\r\n\r\n').encode())
 def read(self):
  data={}
  while True:
   line=self.file.readline()
   if not line:raise ConnectionError('AMI disconnected')
   line=line.decode(errors='replace').strip('\r\n')
   if not line:
    if data:return data
    continue
   if ': ' in line:
    k,v=line.split(': ',1);data[k]=v
 def close(self):
  self.file.close();self.sock.close()

ASTLOG = Path('/var/log/asterisk/messages')

def _confirm_sent(offset, device='quectel0', timeout=6.0):
    # confirm send via Asterisk messages log; the QuectelReport receipt never arrives
    marker=('['+device+'] Successfully sent SMS message').encode()
    try:
        size=ASTLOG.stat().st_size
    except OSError:
        return False
    if size<offset:
        offset=0
    deadline=time.time()+timeout
    while time.time()<deadline:
        try:
            with ASTLOG.open('rb') as f:
                f.seek(offset)
                if marker in f.read():
                    return True
        except OSError:
            return False
        time.sleep(0.25)
    return False

def report(e):
 ident=e.get('Payload');kind=e.get('Type')
 if not isinstance(ident,str) or not re.fullmatch('[a-f0-9]{32}',ident) or kind not in ('0','1','2'):return
 # Older driver versions report just the unique payload. Check the modem too when present.
 where=' WHERE id=? AND direction="out"';params=(ident,)
 if 'Device' in e:
  if not isinstance(e['Device'],str) or not DEVICE.fullmatch(e['Device']):return
  where+=' AND device=?';params+=(e['Device'],)
 if kind=='2':
  # The driver gave up waiting for a delivery report. The message itself was handed to the network earlier.
  with connect() as c:
   c.execute('UPDATE messages SET detail=?'+where+' AND status="submitted"',('模组已发出；有效期内未收到送达报告',*params))
   c.execute('UPDATE messages SET status="unknown",detail=?'+where+' AND status IN ("sending","queued")',('未收到模组确认和送达报告，请核对接收端',*params))
  return
 if e.get('Success') not in ('0','1'):return
 ok=e['Success']=='1'
 state=('delivered' if ok else 'delivery_failed') if kind=='1' else ('submitted' if ok else 'failed')
 with connect() as c:
  detail={'submitted':'运营商已接受，等待送达报告','delivered':'已收到送达报告','failed':'模块发送失败','delivery_failed':'运营商报告送达失败'}[state]
  c.execute('UPDATE messages SET status=?,detail=?'+where+' AND status NOT IN ("delivered","delivery_failed")',(state,detail,*params))

def watcher():
 global AMI_UP
 while True:
  a=None
  try:
   a=AMI(True);AMI_UP=True;a.sock.settimeout(None)
   while True:
    e=a.read()
    if e.get('Event')=='QuectelReport':report(e)
  except Exception:AMI_UP=False;time.sleep(3)
  finally:
   if a:a.close()

def send(value):
 number=value.get('number');body=value.get('body');ident=value.get('id');device=value.get('device','quectel0')
 if not isinstance(device,str) or not DEVICE.fullmatch(device):raise ValueError('模组不存在或已停用')
 if not isinstance(number,str) or not re.fullmatch(r'\+?[0-9]{3,20}',number.strip()):raise ValueError('手机号格式不正确，请勿填写空格或分机号')
 number=number.strip()
 if not isinstance(body,str) or not body.strip() or len(body)>500 or any(ord(x)<32 and x not in '\n\t' for x in body) or any(ord(x)>65535 for x in body):raise ValueError('短信内容需为 1–500 字，暂不支持表情符号或控制字符')
 if not isinstance(ident,str) or not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('请刷新页面后重试')
 # The log names only the modem. Serialize through the final result, but release SQLite before AMI
 # so reports and other modems can still write while a retry on this modem waits.
 with SEND_LOCKS[device]:
  with connect() as c:
   c.execute('BEGIN IMMEDIATE')
   prior=c.execute('SELECT direction,device,number,body,status,detail FROM messages WHERE id=?',(ident,)).fetchone()
   if prior:
    if tuple(prior)[:4]!=('out',device,number,body):raise ValueError('该发送编号已用于其他短信，请检查发送记录')
    return {'id':ident,'status':prior['status'],'detail':prior['detail']}
   if not AMI_UP:raise ValueError('短信控制服务未连接，请稍后重试')
   c.execute('INSERT INTO messages(id,direction,number,body,created,status,detail,device) VALUES(?,?,?,?,?,?,?,?)',(ident,'out',number,body,time.time(),'sending','正在提交',device))
  return _submit(ident,device,number,body)

def _submit(ident,device,number,body):
 a=None;sent=False
 try:
  try:logpos=ASTLOG.stat().st_size
  except OSError:logpos=None
  a=AMI();escaped=body.replace('\\','\\\\').replace('\n','\\n').replace('\r','\\r').replace('\t','\\t')
  sent=True;a.write({'Action':'QuectelSendSMS','ActionID':ident,'Device':device,'Number':number,'Message':escaped,'Report':'yes','Validity':str(VALIDITY_MINUTES),'Payload':ident})
  while True:
   reply=a.read()
   if reply.get('ActionID')==ident:break
  if reply.get('Response')=='Success':
   confirmed=False
   if logpos is not None:
    try:confirmed=_confirm_sent(logpos,device)
    except Exception:confirmed=False
   if confirmed:
    status='submitted';detail='模组已确认发出，等待送达报告'
   else:
    status='queued';detail='已加入发送队列；暂未收到模组确认'
  elif reply.get('Response')=='Error':
   status='failed';detail='模块拒绝发送，请检查 EC20 状态'
  else:
   raise ValueError('incomplete AMI reply')
 except Exception:
  status='unknown' if sent else 'failed';detail='提交结果未知，请核对接收端，避免重复发送' if sent else '连接失败，未发送'
 finally:
  if a:
   try:a.close()
   except OSError:pass
 with connect() as c:
  # The report listener can finish before the AMI action returns.
  c.execute('UPDATE messages SET status=?,detail=? WHERE id=? AND status="sending"',(status,detail,ident))
  return dict(c.execute('SELECT id,status,detail FROM messages WHERE id=?',(ident,)).fetchone())

def start():
 init()
 with connect() as c:c.execute('UPDATE messages SET status="unknown",detail="服务重启前提交结果未确认，请核对接收端" WHERE status="sending"')
 threading.Thread(target=watcher,daemon=True).start();threading.Thread(target=worker,daemon=True).start()

def agi():
 env={}
 while True:
  line=sys.stdin.readline().rstrip('\r\n')
  if not line:break
  if ': ' in line:
   k,v=line.split(': ',1);env[k]=v
 def get(name):
  print('GET FULL VARIABLE ${'+name+'}',flush=True);reply=sys.stdin.readline().strip()
  m=re.match(r'200 result=1 \((.*)\)$',reply);return m[1] if m else ''
 body=base64.b64decode(get('SMS_BASE64'),validate=True).decode('utf-8',errors='replace');ts=get('SMS_TS')
 # the driver names the modem in QUECTELNAME, and uses it as the caller name of this hand-off channel
 device=next((d for d in (get('QUECTELNAME'),env.get('agi_calleridname','')) if DEVICE.fullmatch(d)),'quectel0')
 init();incoming(env.get('agi_callerid','unknown'),body,ts,device)
if __name__=='__main__':
 os.umask(0o077)
 if len(sys.argv)>1 and sys.argv[1]=='agi':agi()
