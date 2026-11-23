"""Counterbalance the transport-only control using the frozen 1.5.1 registered graph."""
import argparse,json,sys,subprocess
from pathlib import Path
parser=argparse.ArgumentParser()
parser.add_argument('--snapshot',type=Path,required=True)
parser.add_argument('--state',type=Path,required=True)
parser.add_argument('--model-runtime',type=Path,required=True)
opts=parser.parse_args()
tmp=opts.snapshot.resolve(); base=Path(__file__).resolve().parent; out=base/'cache-control'
out.mkdir(exist_ok=True)
sys.path[:0]=[str(tmp/'tools'),str(tmp/'server')];import local_environment as l
l.STATE=opts.state.resolve(); s=l.verified(l.read_state())
env=l.environment(s)
def go(arm, case):
    (out/arm).mkdir(exist_ok=True); path=out/arm/(case+'-r1.json')
    if path.exists():raise SystemExit('Refusing to replace an observation')
    en={**env,'PDOS_PROMPT_AB_ARM':json.dumps({'name':arm,'prompt_version':'1.5.1-grounded-reply-draft','model':'MiniMax-M3'}),'PDOS_PROMPT_AB_REPEAT':'1','PDOS_PROMPT_AB_ONLY':case,'PDOS_PROMPT_AB_CASES':str(base/'cases.json'),'PDOS_PROMPT_AB_REAL':str(opts.model_runtime.resolve()),'PDOS_PROMPT_AB_OUTPUT_DIR':str(out/arm)}
    with (out/(case+'-'+arm+'.log')).open('w') as f:
        code=subprocess.run([sys.executable,'-c',WORKER],cwd=tmp/'server',env=en,stdout=f,stderr=subprocess.STDOUT).returncode
    if code:raise SystemExit(f'{arm} {case} failed: {code}')
    print(case,arm,flush=True)
WORKER = """
import json,os,sys,hashlib,pytest
from pathlib import Path
from pdos_next.providers import agent_client
arm=json.loads(os.environ['PDOS_PROMPT_AB_ARM'])['name']
if arm=='A': agent_client.cache_example=lambda route,schema: []
original=agent_client.request_body
def capture(*args,**kwargs):
    body=original(*args,**kwargs)
    out=Path(os.environ['PDOS_PROMPT_AB_OUTPUT_DIR'])
    path=out/(os.environ['PDOS_PROMPT_AB_ONLY']+'-wire.json')
    # The governance gateway holds an import of the original function;
    # this wrapper runs at the actual client boundary.
    if not path.exists():
        msgs=body['messages']
        idx=next(i for i,m in enumerate(msgs) if m['role']=='user' and isinstance(m['content'],str) and '"type": "run_context"' in m['content'][:40])
        prefix=[m for m in msgs[:idx] if m['role'] not in ('tool','assistant')]
        obj={'messages':prefix,'tools':body['tools'],'remaining_request':{k:v for k,v in body.items() if k not in ('tools','messages')}}
        raw=json.dumps(obj,ensure_ascii=False,sort_keys=True).encode()
        path.write_text(json.dumps({'static_sha256_without_example':hashlib.sha256(raw).hexdigest(),'paired_example':any(m.get('tool_call_id')=='pdos_protocol_example' for m in msgs[:idx])})+'\\n')
    return body
agent_client.request_body=capture
sys.exit(pytest.main(['tests/agent/kernel/test_eval_prompt_ab_real_pg.py','-q','-s','-p','no:cacheprovider']))
"""
if __name__=='__main__':
 for arm,case in [('A','P02'),('B','P02'),('B','P03'),('A','P03')]:go(arm,case)
