"""For use by a worker after approval and capacity checks."""
import json,time,pathlib,urllib.request

def request(path,body=None):
    token=(pathlib.Path.home()/'.subscription-allocator/token').read_text().strip()
    req=urllib.request.Request('http://127.0.0.1:18763/v1/'+path,
        data=json.dumps(body).encode() if body else None,
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=5) as r:
        return json.load(r)

def wait_for_slot(eligible):
    while True:
        result=request('claim',{'eligible':eligible()})
        if result['pool']:
            return result['pool']
        time.sleep(result['retryAfterSeconds'])

if __name__=='__main__':
    print(json.dumps(request('quotas'),indent=2))
