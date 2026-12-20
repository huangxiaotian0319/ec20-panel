import importlib.util, pathlib, sys, tempfile, time, fcntl, json
from unittest.mock import patch
real_sleep=time.sleep
root=pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root))
spec=importlib.util.spec_from_file_location('diagnostics',root/'diagnostics.py');d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)
class SMS:
 def health(self):return {'connected':True}
 def bark_settings(self):return {'targets':[{'enabled':True}]}
class CLI:
 def __init__(self):self.calls=0;self.state='Free';self.actions=[]
 def __call__(self,c):
  if c=='quectel show device state quectel0':return f'Device : quectel0\nState : {self.state}\nVoice : Yes\nSMS : Yes\nIMSI : 123456789\nGSM Registration Status : Registered, home network\nCalls/Channels : {self.calls}\nTasks in queue : 0\nCommands in queue : 0\n'
  if c=='core show channels count':return f'{self.calls} active channels\n'
  if c=='pjsip show contacts':return ' Contact: 1001/sip:1001@test'
  self.actions.append(c);self.state='Free';return 'scheduled'
with tempfile.TemporaryDirectory() as tmp:
 d.DATA=pathlib.Path(tmp);d.eventlog.DATA=d.DATA;cli=CLI();d.configure(cli,SMS())
 p=d.status(True);assert p['safe_to_repair'] and p['ready'] and p['registered_clients']==1
 assert '123456789' not in json.dumps(p)
 cli.calls=1
 try:d.start_repair();raise AssertionError('must refuse active call')
 except d.RepairConflict:pass
 assert not cli.actions
 cli.calls=0
 with (d.DATA/'ec20-repair.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  try:d.start_repair();raise AssertionError('must respect host lock')
  except d.RepairConflict:pass
 assert d.start_repair()['state']=='success' and not cli.actions
 cli.state='GSM not registered'
 with patch.object(d,'notify'),patch.object(d.time,'sleep'):
  job=d.start_repair()
  for _ in range(1000):
   if d.job_status()['state']!='running':break
   real_sleep(.01)
 assert d.job_status()['state']=='success' and cli.actions==['quectel restart gracefully quectel0']
 cli.state='GSM not registered'
 try:d.start_repair();raise AssertionError('must respect cooldown')
 except d.RepairConflict:pass
 d.CLI=lambda c:''
 assert not d.status(True)['safe_to_repair']
 print('PASS: active-call guard, shared lock, healthy no-op, asynchronous recovery, cooldown, unknown-state guard, sensitive identifier exclusion')
with tempfile.TemporaryDirectory() as tmp:
 d.DATA=pathlib.Path(tmp);d.eventlog.DATA=d.DATA;cli=CLI();d.configure(cli,SMS())
 tick=[0]
 def clock():tick[0]+=5;return tick[0]
 class InlineThread:
  def __init__(self,target,args,**kw):self.target,self.args=target,args
  def start(self):self.target(*self.args)
 with patch.object(d,'notify'),patch.object(d.threading,'Thread',InlineThread),patch.object(d.time,'sleep'),patch.object(d.time,'monotonic',clock),patch.object(d.modem,'available',return_value=True),patch.object(d.modem,'reboot') as reboot:
  assert d.start_repair(reboot_only=True)['state']=='success'
 assert not cli.actions
 reboot.assert_called_once_with('quectel0')
 row=d.eventlog.query()['items'][0]
 assert row['reason_code']=='manual_operation' and row['status']=='recovered'
 assert [a['action'] for a in row['actions']]==['manual','modem','recovered']
 cli.calls=1
 try:d.start_repair(reboot_only=True);raise AssertionError('reboot must refuse active call')
 except d.RepairConflict:pass
 print('PASS: explicit reboot works when healthy, only CFUN sent, journal timing, active-call guard')
