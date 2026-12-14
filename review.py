"""Bellhaven CRM review. Python 3.10+, standard library only."""
import argparse, getpass, hashlib, hmac, html, json, os, re, secrets, sqlite3, sys
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urljoin, urlsplit, urlencode, parse_qs, quote
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError

ORIGIN = "https://analyst-assessment-production.up.railway.app"
API = "/api/v1"
PARENT = "Bellhaven Senior Living"
DB = os.environ.get("BELLHAVEN_STATE", "bellhaven-local.sqlite3")
DEFAULT_PORT = 8765
H = html.escape

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
OPENER = build_opener(NoRedirect)

def fetch(url, token=None, method="GET", payload=None):
    if urlsplit(url).netloc != urlsplit(ORIGIN).netloc or urlsplit(url).scheme != "https":
        raise ValueError("Unexpected destination")
    headers = {"Accept":"application/json" if token else "text/html","User-Agent":"Bellhaven-assessment/1.0"}
    if token: headers["Authorization"]="Bearer "+token
    if payload is not None: headers["Content-Type"]="application/json"
    try:
        with OPENER.open(Request(url, None if payload is None else json.dumps(payload).encode(), headers, method=method), timeout=20) as f:
            raw = f.read(2_000_000).decode("utf-8")
            return json.loads(raw) if token else raw
    except HTTPError as e:
        raise RuntimeError(f"{method} {urlsplit(url).path}: HTTP {e.code}") from None

class Page(HTMLParser):
    def __init__(self, raw):
        super().__init__(convert_charrefs=True); self.links=[]; self.fields=[]; self.part=None; self.buf=[]; self.feed(raw)
    def handle_starttag(self,t,attrs):
        if t=="a": self.links.append(dict(attrs).get("href",""))
        if t in ("h1","dt","dd"): self.part=t; self.buf=[]
        if t in ("br","span") and self.part=="dd": self.buf.append("\n")
    def handle_endtag(self,t):
        if t=="span" and self.part=="dd":self.buf.append("\n")
        if t==self.part:
            self.fields.append((t,"".join(self.buf).strip())); self.part=None
    def handle_data(self,v):
        if self.part:self.buf.append(v)

def scrape():
    public=lambda path:fetch(urljoin(ORIGIN,path))
    index="/communities"; visited=set(); directory=set(); all_details=set()
    for a in Page(public("/")).links:
        if re.fullmatch(r"/communities/[^/?#]+",a):all_details.add(a)
    page_no=0; expected=None
    while index:
        if index in visited or len(visited)>=30: raise RuntimeError("Directory pagination loop")
        visited.add(index); raw=public(index); page=Page(raw); page_no+=1
        m=re.search(r"Page (\d+) of (\d+)\s*·\s*(\d+) communities listed",raw)
        if not m or int(m[1])!=page_no:raise RuntimeError("Cannot verify directory page")
        if expected is None:expected=int(m[3])
        if expected!=int(m[3]):raise RuntimeError("Directory changed during scan; rerun")
        directory.update(a for a in page.links if re.fullmatch(r"/communities/[^/?#]+",a))
        index=f"/communities?page={page_no+1}" if page_no<int(m[2]) else None
        if index and index not in page.links:raise RuntimeError("Next page link missing")
    if len(directory)!=expected:raise RuntimeError("Directory count does not reconcile")
    all_details.update(directory)
    def detail(path):
        p=Page(public(path)); fields={}; term=None; name=None
        for kind,v in p.fields:
            if kind=="h1":name=v
            elif kind=="dt":term=v.lower()
            elif kind=="dd" and term:fields[term]=v
        parts=[x.strip() for x in fields.get("address","").splitlines() if x.strip()]
        if len(parts)<2:raise RuntimeError("Missing address: "+path)
        loc=re.fullmatch(r"(.+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?",parts[-1])
        care=[x.strip() for x in fields.get("care offerings","").splitlines() if x.strip()]
        if not name or not loc or not care:raise RuntimeError("Incomplete facility detail: "+path)
        return dict(name=name,street=" ".join(parts[:-1]),city=loc[1],state=loc[2],zip=loc[3],care=care,source=urljoin(ORIGIN,path))
    with ThreadPoolExecutor(max_workers=5) as pool:
        return list(pool.map(detail,sorted(all_details)))

ALIASES={"street":("billing_street","street","address"),"city":("billing_city","city"),
         "state":("billing_state","state"),"zip":("billing_zip","zip","postal_code"),
         "care":("care_type","care_offerings")}
def field(a,k):return next((x for x in ALIASES.get(k,(k,)) if x in a),ALIASES.get(k,(k,))[0])
def value(a,k):return a.get(field(a,k))
def ident(a):
    v=a.get("id") or a.get("account_id")
    if not v:raise RuntimeError("Account ID missing")
    return str(v)
def unwrap(a):
    if not isinstance(a,dict):raise RuntimeError("Unexpected CRM account response")
    for k in ("account","data","record"):
        if isinstance(a.get(k),dict):return a[k]
    return a
class CRM:
    def __init__(self,token):
        if not token:raise ValueError("Set the sandbox API token first")
        self.token=token
    def call(self,path,method="GET",data=None):return fetch(ORIGIN+API+path,self.token,method,data)
    def accounts(self):
        out=[]; seen=set()
        for page in range(1,51):
            data=self.call("/accounts?"+urlencode({"page":page,"page_size":50}))
            meta=data if isinstance(data,dict) else {}
            rows=data if isinstance(data,list) else next((meta[k] for k in ("accounts","items","results","records","data") if isinstance(meta.get(k),list)),None)
            if rows is None and isinstance(meta.get("data"),dict):
                meta={**meta,**meta["data"]};rows=next((meta[k] for k in ("accounts","items","results","records") if isinstance(meta.get(k),list)),None)
            if rows is None:raise RuntimeError("Account listing has an unknown response shape")
            for row in rows:
                key=ident(row)
                if key in seen:raise RuntimeError("Account page repeated; stop rather than trust incomplete listing")
                seen.add(key);out.append(row)
            total=meta.get("total",meta.get("total_count"))
            if isinstance(total,int):
                if len(out)==total:return out
                if not rows or len(out)>total:raise RuntimeError("Account pagination total does not reconcile")
            elif len(rows)<50:return out
        raise RuntimeError("Account pagination did not terminate")
    def get(self,id):return unwrap(self.call("/accounts/"+quote(str(id),safe="")))
    def patch(self,id,data):return unwrap(self.call("/accounts/"+quote(str(id),safe=""),"PATCH",data))
    def create(self,data):return unwrap(self.call("/accounts","POST",data))

def norm(v):return " ".join(re.findall(r"[a-z0-9]+",str(v or "").lower().replace("&"," and ")))
STREET={"street":"st","avenue":"ave","road":"rd","drive":"dr","lane":"ln","boulevard":"blvd","court":"ct","highway":"hwy","north":"n","south":"s","east":"e","west":"w","parkway":"pkwy","place":"pl","circle":"cir","trail":"trl","northwest":"nw","northeast":"ne","southwest":"sw","southeast":"se","pike":"pk"}
def addr(v):return " ".join(STREET.get(x,x) for x in norm(v).split())
def alnum(v):return norm(v).replace(" ","")
BRAND_AND_GENERIC={"bellhaven","at","of","the","senior","living","care","nursing","centre","center","assisted","retirement","home","community","campus","rehabilitation","and","short","term"}
def distinctive(name):return set(norm(name).split())-BRAND_AND_GENERIC
def financially_empty(a):
    try:return float(a["lifetime_revenue"])==0 and float(a["outstanding_ar"])==0
    except (KeyError,ValueError,TypeError):return False
def billing_guard(a):
    try:return float(str(a["lifetime_revenue"]).replace(",","").replace("$",""))>0 and float(str(a["outstanding_ar"]).replace(",","").replace("$",""))>0
    except (ValueError,TypeError,KeyError):raise RuntimeError("Cannot verify billing history and outstanding AR; no ownership write")
def status(a):return norm(a.get("status"))
def inactive(a):return status(a)=="inactive" or bool(a.get("duplicate_of_account") or a.get("chow_current_account"))
def care(c):return " | ".join({"Memory Support":"Memory Care","Short-Term Rehabilitation & Nursing":"Skilled Nursing"}.get(x,x) for x in c)
def description(a):return {k:value(a,k) for k in ("name","street","city","state","zip","care","status","parent_id","lifetime_revenue","outstanding_ar")}
def fingerprint(a):
    if a is None:return None
    return {**description(a),"chow_current_account":a.get("chow_current_account"),"duplicate_of_account":a.get("duplicate_of_account"),"note":a.get("note")}

def candidates(f,accounts,parent_id):
    scored=[]
    for a in accounts:
        if inactive(a) or ident(a)==parent_id:continue
        s=addr(value(a,"street")); z=alnum(value(a,"zip"))[:5]; state=norm(value(a,"state"))
        same_st=bool(s) and s==addr(f["street"])
        same_zip=bool(z) and z==f["zip"]
        same_city=norm(value(a,"city"))==norm(f["city"])
        same_state=state==norm(f["state"])
        name=SequenceMatcher(a=norm(a.get("name")),b=norm(f["name"]),autojunk=False).ratio()
        if same_st and (same_zip or (same_city and same_state)):
            rank=0.85+0.11*name+0.02*same_zip+0.01*same_city+0.01*(str(a.get("parent_id"))==parent_id)+0.035*(norm(a.get("name"))==norm(f["name"]))
            evidence="Street matches; ZIP or city/state corroborates"
        elif same_city and same_state and name>=0.86:
            rank=0.55+0.2*name; evidence="Name and city/state similar; address not corroborated"
        elif same_zip and same_city and same_state and len(distinctive(a.get("name")) & distinctive(f["name"]))>=2:
            rank=0.63; evidence="Same city and ZIP with shared distinctive name tokens, but the street differs"
        elif (same_zip or (same_city and same_state)) and name>=0.70:
            rank=0.45+0.2*name; evidence="Similar name and nearby address; manual check"
        else:continue
        scored.append((rank,a,evidence,same_st))
    return sorted(scored,key=lambda c:(-c[0], norm(value(c[1],"street"))!=norm(f["street"]),ident(c[1])))

def proposals(facilities,accounts):
    ps=[]; states=[]; claimed=set(); protected=set()
    parents=[a for a in accounts if norm(a.get("name")) in (norm(PARENT),norm(PARENT+" (Parent Account)")) and not a.get("parent_id") and not inactive(a)]
    if len(parents)!=1:raise RuntimeError("Expected one active Bellhaven parent company; no proposals generated")
    pid=ident(parents[0])
    sample=max((a for a in accounts if ident(a)!=pid),key=lambda a:sum(value(a,k) is not None for k in ("street","city","state","zip","care")),default={})
    ranked=[(f,candidates(f,accounts,pid)) for f in facilities]
    # Do not choose a winner if two public locations compete for the same CRM record.
    head_ids=[ident(c[0][1]) for _,c in ranked if c and c[0][0]>=.85]
    competing={x for x in head_ids if head_ids.count(x)>1}
    def add(kind,f,a,reason,changes=None,extra=None,safe=True):
        id=ident(a) if a else None
        evidence={"kind":kind,"website":f,"id":id,"before":fingerprint(a),"changes":changes or {},"extra":extra or {},"reason":reason,"safe":safe}
        # Decision key excludes mutable prose; unchanged decisions remain suppressed.
        key_data=[kind,id,f.get("source") if f else None,evidence["before"],evidence["changes"],evidence["extra"]]
        evidence["key"]=hashlib.sha256(json.dumps(key_data,sort_keys=True).encode()).hexdigest()
        ps.append(evidence)
    for f,c in ranked:
        protected.update(ident(a) for _,a,_,_ in c)
        if not c:
            desired={field(sample,k):v for k,v in f.items() if k not in ("source","care")}
            desired.update({field(sample,"care"):care(f["care"]),"parent_id":pid,"status":"Active"})
            add("create",f,None,"No plausible match in the full active CRM; verify address before creating.",desired)
            continue
        score,a,why,_=c[0]; aid=ident(a)
        near=[other for rank,other,_,same_street in c if rank>=.85 and score-rank<.025]
        close_duplicates=(len(near)>1 and all(norm(z.get("name"))==norm(f["name"]) and
            addr(value(z,"street"))==addr(f["street"]) and str(z.get("parent_id"))==pid and
            alnum(value(z,"zip"))[:5]==f["zip"] and financially_empty(z) for z in near))
        if score<.85 or aid in competing or (len(near)>1 and not close_duplicates):
            add("ambiguous",f,a,why+"; evidence is insufficient to write.",extra={"candidates":[description(y)|{"id":ident(y),"score":round(x,3),"evidence":z} for x,y,z,_ in c[:4]]},safe=False)
            continue
        claimed.add(aid)
        parent_changed=str(a.get("parent_id"))!=pid
        fields={}
        if norm(a.get("name"))!=norm(f["name"]):fields["name"]=f["name"]
        if parent_changed:fields["parent_id"]=pid
        desired={field(a,k):f[k] for k in ("name","street","city","state","zip")}
        if not fields:states.append({"name":f["name"],"id":aid,"evidence":why})
        elif parent_changed:
            try:needs_chow=billing_guard(a)
            except RuntimeError:
                add("ambiguous",f,a,"Ownership differs but billing fields need verification.",safe=False)
            else:
                if needs_chow:
                    desired.update({field(a,"care"):care(f["care"]),"parent_id":pid,"status":"Active"})
                    add("chow",f,a,why+"; billing history and open AR: preserve the old parent and link to a new account.",desired)
                else:add("update",f,a,why+"; billing permits direct re-parenting.",fields)
        else:add("update",f,a,why+"; website name differs.",fields)
        # Same street alone is insufficient to retire a second account; require very
        # similar names and no financial history on the losing record.
        for _,other,_,same in c[1:]:
            oid=ident(other)
            if not same or oid in head_ids or oid in claimed:continue
            similar=SequenceMatcher(a=norm(other.get("name")),b=norm(a.get("name")),autojunk=False).ratio()
            clean=financially_empty(other)
            if similar>=.84 and clean:
                add("duplicate",f,other,"Same corroborated address and nearly identical name; losing record has no billing history or AR.",
                    {"status":"Inactive","duplicate_of_account":aid,"note":"Duplicate facility; retaining the corroborated CRM account."},extra={"survivor":description(a),"survivor_id":aid,"survivor_fingerprint":fingerprint(a)})
    for a in accounts:
        aid=ident(a)
        if str(a.get("parent_id"))==pid and aid not in protected and not inactive(a) and status(a)!="needs review":
            prior=a.get("note") or ""
            reason="Not found after a complete website scan; absence alone is not proof of closure or a new owner."
            add("not_listed",None,a,reason,{"status":"Needs Review","note":(prior+"\n" if prior else "")+reason})
    return ps,states

def connect(path=DB):
    c=sqlite3.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS queue(key TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL, memo TEXT, created_id TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS info(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
    return c

def scan(crm,c):
    fs=scrape(); ac=crm.accounts()
    if not fs or not ac:raise RuntimeError("Empty source or CRM snapshot; no queue changes")
    ps,good=proposals(fs,ac)
    with c:
        c.execute("UPDATE queue SET status='stale' WHERE status='pending'")
        for p in ps:
            c.execute("INSERT INTO queue VALUES(?,?,'pending',NULL,NULL) ON CONFLICT(key) DO UPDATE SET proposal=excluded.proposal,status='pending' WHERE queue.status='stale'",(p["key"],json.dumps(p)))
        c.execute("INSERT OR REPLACE INTO info VALUES('scan',?)",(json.dumps({"website":len(fs),"crm":len(ac),"matches":good}),))
    return len(fs),len(ac),len(good),sum(1 for _ in c.execute("SELECT 1 FROM queue WHERE status='pending'"))

def approve(crm,c,key):
    row=c.execute("SELECT proposal,status FROM queue WHERE key=?",(key,)).fetchone()
    if not row or row[1]!="pending":raise RuntimeError("Proposal is no longer pending")
    p=json.loads(row[0]); kind=p["kind"]; aid=p["id"]; data=p["changes"]; after=None
    if not p["safe"]:raise RuntimeError("This proposal can only be rejected; investigate first")
    if aid:
        fresh=crm.get(aid)
        if fingerprint(fresh)!=p["before"]:raise RuntimeError("Account changed since the scan; refresh proposals")
        if kind in ("chow","update") and ("parent_id" in data) and billing_guard(fresh)!=(kind=="chow"):
            raise RuntimeError("Billing flags changed; scan again")
    if kind=="duplicate":
        survivor=crm.get(p["extra"]["survivor_id"])
        if fingerprint(survivor)!=p["extra"]["survivor_fingerprint"]:raise RuntimeError("Duplicate survivor changed; scan again")
    if kind in ("create","chow"):
        # Re-scan account list immediately before creating; refuse a second active record under the same parent at this address.
        current=crm.accounts()
        f=p["website"]
        for a in current:
            if not inactive(a) and str(a.get("parent_id"))==str(data.get("parent_id")) and addr(value(a,"street"))==addr(f["street"]) and alnum(value(a,"zip"))[:5]==f["zip"]:
                raise RuntimeError("Account now exists at this address under Bellhaven; scan again")
    # A timed-out write may have succeeded: preserve state and never auto-retry it.
    with c:c.execute("UPDATE queue SET status='applying' WHERE key=?",(key,))
    try:
        if kind in ("create","chow"):
            new=crm.create(data); nid=ident(new)
            with c:c.execute("UPDATE queue SET created_id=? WHERE key=?",(nid,key))
            after=crm.get(nid)
            if str(after.get("parent_id"))!=str(data["parent_id"]) or norm(after.get("name"))!=norm(data["name"]):
                raise RuntimeError("Creation did not verify; check CRM before retrying")
            if kind=="chow":
                crm.patch(aid,{"chow_current_account":nid})
                old=crm.get(aid)
                prior=dict(p["before"]);prior["chow_current_account"]=nid
                if fingerprint(old)!=prior:raise RuntimeError("Old billing account did not verify; inspect it manually")
        else:
            crm.patch(aid,data);after=crm.get(aid)
            if any(str(after.get(k) or "")!=str(v or "") for k,v in data.items()):
                raise RuntimeError("Read-back does not match the requested change")
    except Exception:
        with c:c.execute("UPDATE queue SET status='check CRM',memo='A write may have succeeded. Inspect account and journal before attempting another change.' WHERE key=?",(key,))
        raise
    with c:c.execute("UPDATE queue SET status='approved',memo=? WHERE key=?",(f"Read-back verified: {ident(after)}",key))

def reject(c,key):
    with c:c.execute("UPDATE queue SET status='rejected',memo='Reviewer declined' WHERE key=? AND status='pending'",(key,))

def esc(x):return H(str(x if x is not None else "—"),quote=True)
CSS="body{font:16px system-ui;background:#f2f5f8;color:#152a3a;margin:0}main{max-width:1000px;margin:35px auto;padding:0 20px}header,article{background:white;border:1px solid #dbe3e9;padding:20px;margin:12px 0;border-radius:12px}h1,h2{margin:0 0 10px}button{cursor:pointer;background:#146357;color:white;border:0;border-radius:8px;padding:10px 15px;margin:8px 6px 0 0;font-weight:bold}button.no{background:#445464}details{margin:8px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef3f5;padding:12px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:10px}.tag{font-weight:bold;color:#0b655a}.warn{color:#8e3900;font-weight:bold}.muted{color:#506879}"
def render(c,nonce,msg):
    info=c.execute("SELECT value FROM info WHERE key='scan'").fetchone()
    d=json.loads(info[0]) if info else None
    totals=dict(c.execute("SELECT status,count(*) FROM queue WHERE status!='stale' GROUP BY status"))
    def btn(key,k,label,style=""):
        return f'<button name="action" value="{esc(k+":"+key)}" class="{style}">{esc(label)}</button>'
    cards=[]
    for payload,status,memo,created in c.execute("SELECT proposal,status,memo,created_id FROM queue WHERE status!='stale' ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, rowid"):
        p=json.loads(payload); f=p.get("website"); cur=p.get("before"); key=p["key"]
        name=(f or cur or {}).get("name","Account")
        src=f'<a href="{esc(f["source"])}" target="_blank" rel="noreferrer">Website evidence</a>' if f else "Not listed in the scanned directory"
        fmt=lambda q:esc(json.dumps(q,indent=2,ensure_ascii=False) if q is not None else "No record")
        cards.append(f'<article><div class="tag">{esc(p["kind"].replace("_"," "))} · {esc(status)}</div><h2>{esc(name)}</h2>'
          f'<div>{esc(p["reason"])}</div><p>{src} · CRM ID {esc(p["id"])} · New ID {esc(created)}</p>'
          f'<details><summary>Compare source, current CRM and proposed change</summary><div class="grid"><div>Website<pre>{fmt(f)}</pre></div><div>Current CRM<pre>{fmt(cur)}</pre></div><div>Proposed change<pre>{fmt(p["changes"])}</pre></div></div>'
          +(f'<pre>{fmt(p["extra"])}</pre>' if p["extra"] else "")+'</details>'
          + (f'<p class="muted">{esc(memo)}</p>' if memo else "")
          + ((btn(key,"approve","Approve and write") if p["safe"] else "")+btn(key,"reject","Reject","no") if status=="pending" else "")+'</article>')
    counts=" · ".join(f"{n} {k}" for k,n in totals.items()) or "No proposals yet."
    matches=f'<details><summary>{len(d["matches"])} confident matches needing no changes</summary><ul>'+''.join(f'<li>{esc(x["name"])} · {esc(x["id"])}</li>' for x in d["matches"])+"</ul></details>" if d else ""
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
       '<title>Bellhaven CRM Review</title><style>'+CSS+'</style><main><header><h1>Bellhaven CRM Review</h1>'
       '<p>Scan reads the site and CRM. Only an explicit approval can write.</p>'
       +(f'<p>{d["website"]} website locations · {d["crm"]} CRM accounts</p>' if d else "")+f'<p>{esc(counts)}</p>{matches}'
       + (f'<p class="warn">{esc(msg)}</p>' if msg else "")+ f'<form method="POST"><input type="hidden" name="nonce" value="{esc(nonce)}">'
       +btn("","scan","Scan (read only)")+'</header>'+''.join(cards)+'</form></main></html>').encode()

def serve(crm,c,port):
    nonce=secrets.token_urlsafe(24); local=f"127.0.0.1:{port}"; message=""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path!="/" or self.headers.get("Host")!=local:self.send_error(404);return
            out=render(c,nonce,message)
            self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(out)
        def do_POST(self):
            nonlocal message
            if self.path!="/" or self.headers.get("Host")!=local or self.headers.get("Origin") not in (None,"http://"+local):
                self.send_error(403);return
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<10000:raise ValueError()
                q=parse_qs(self.rfile.read(size).decode()); choice=q["action"][0]
                if not hmac.compare_digest(q.get("nonce",[""])[0],nonce):self.send_error(403);return
                act,key=choice.split(":",1)
                if act=="scan":
                    x=scan(crm,c);message=f"Scan complete: {x[0]} website locations, {x[1]} CRM accounts, {x[3]} pending proposals."
                elif act=="approve":approve(crm,c,key);message="Approved and verified in CRM."
                elif act=="reject":reject(c,key);message="Rejected. CRM unchanged."
                else:raise ValueError("Unknown action")
            except Exception as e:message=str(e) or "Request did not complete; inspect the queue."
            self.send_response(303);self.send_header("Location","/");self.end_headers()
    print("Open http://"+local+"  (Ctrl+C to stop)",flush=True)
    with HTTPServer(("127.0.0.1",port),Handler) as server:server.serve_forever()

def main():
    ap=argparse.ArgumentParser();ap.add_argument("mode",choices=["scrape","scan","serve"]);ap.add_argument("--port",type=int,default=DEFAULT_PORT)
    args=ap.parse_args()
    if args.mode=="scrape":
        print(json.dumps(scrape(),indent=2));return
    token=os.environ.get("BELLHAVEN_TOKEN") or getpass.getpass("Paste sandbox API token (hidden): ")
    crm=CRM(token.strip());c=connect()
    if args.mode=="scan":print("Website / CRM / no-change / pending:",scan(crm,c))
    else:serve(crm,c,args.port)

if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:pass
    except Exception as e:print(f"Stopped: {e}",file=sys.stderr);sys.exit(1)
