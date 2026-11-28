import tempfile, pathlib, json, sys, importlib, threading
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent))
import eventlog as e
with tempfile.TemporaryDirectory() as d:
 e.DATA=pathlib.Path(d)
 e.observe('busy',0,{},100);assert e.query()['total']==0
 e.observe('unhealthy',1,{'state':'Not connected','IMSI':'secret'},100)
 e.observe('unhealthy',3,{},220)
 ident=e.action('channel','重连',now=225)
 r=e.query()['items'][0];assert r['status']=='repairing' and r['resolved_at'] is None and 'IMSI' not in r['evidence']
 assert e.action('manual','手动接续',source='manual',now=230)==ident
 e.observe('healthy',0,{'state':'Free'},280)
 r=e.query()['items'][0];assert r['duration_seconds']==180 and r['repair_seconds']==55 and r['resolved_at']==280
 e.observe('unhealthy',1,{},300);e.observe('healthy',0,{},310)
 assert e.query()['items'][0]['status']=='transient'
 assert e.query(status='open')['total']==0
 assert e.csv_export().startswith('\ufeff')
 try:e.query(status='bad');raise AssertionError()
 except ValueError:pass
 def check():
  for _ in range(10):e.observe('healthy')
 ts=[threading.Thread(target=check) for _ in range(4)]
 for t in ts:t.start()
 for t in ts:t.join()
with tempfile.TemporaryDirectory() as d:
 e.DATA=pathlib.Path(d)
 (e.DATA/'watchdog-notifications.json').write_text(json.dumps([{'id':'100-outage','created':100,'body':'通道异常'},{'id':'100-recovered','created':300}]))
 (e.DATA/'watchdog-recoveries').write_text('110 channel\n500 modem\n')
 e.import_history();n=e.query()['total'];e.import_history();assert e.query()['total']==n==2
 row=next(r for r in e.query()['items'] if r['detected_at'] is None);assert row['duration_seconds'] is None and row['resolved_at'] is None
print('PASS: lifecycle, recovery timing, transient, busy protection, dedup, history import, filters, CSV, concurrent writes')
