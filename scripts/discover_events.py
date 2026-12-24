"""Append explicit, uniquely named roles from public NKUA articles and programmes."""
import collections, hashlib, json, re, subprocess, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlsplit, quote
from bs4 import BeautifulSoup

BASE = 'https://toumbous.github.io/theatre-phd-registry/dissertations.json'
ROOTS = ['https://hub.uoa.gr/?s=θεατρικών+σπουδών',
         'https://www.theatre.uoa.gr/anakoinoseis_kai_ekdiloseis/didaktorika',
         'https://www.theatre.uoa.gr/anakoinoseis_kai_ekdiloseis/ekdiloseis']
HOSTS = {'hub.uoa.gr','www.theatre.uoa.gr','drama-performance-education.theatre.uoa.gr'}
ROLES = {'εισηγηση':'Εισήγηση','εισηγητης':'Εισήγηση','εισηγητρια':'Εισήγηση',
         'ανακοινωση':'Εισήγηση','προεδρια':'Προεδρία','οργανωτικη επιτροπη':'Οργανωτική επιτροπή',
         'εκθετων καλλιτεχνης':'Εκθέτων καλλιτέχνης','εκθετουσα καλλιτεχνις':'Εκθέτουσα καλλιτέχνις',
         'ομιλητης':'Ομιλία','ομιλητρια':'Ομιλία','συντονισμος':'Συντονισμός'}

def norm(s):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD',s.lower()) if not unicodedata.combining(c)).split())

def fetch(url):
    p=urlsplit(url)
    if url!=BASE and (p.scheme!='https' or p.netloc not in HOSTS):
        return None
    try:
        return subprocess.check_output(['curl','-gfs','--max-time','18','--max-filesize','18000000',quote(url,safe=':/?=&%+')],timeout=22)
    except subprocess.SubprocessError:
        return None

def links(doc,url):
    for tag in doc.select('a[href]'):
        u=urljoin(url,tag['href']).split('#')[0]
        if urlsplit(u).netloc in HOSTS and u.startswith('https://'):
            yield u

def people(items,rows):
    known={norm(r['person']):r['person_id'] for r in rows}
    idx=collections.defaultdict(list)
    for i in items:
        name=i['name'].strip()
        if len(name.split())>=2 and all(len(w.strip('.'))>1 for w in name.split()):
            idx[norm(name)].append(i)
    return {k:(known.get(k,'registry-'+str(v[0]['id'])),v[0]['name']) for k,v in idx.items()
            if len(v)==1 and v[0]['status']=='active'}

def matches(text,index):
    for line in text.splitlines():
        # A standalone label and one full name. Never infer a role from nearby text.
        m=re.fullmatch(r'([^:]{3,35})\s*:\s*([^:]{4,100})',norm(line))
        if not m: continue
        label,name=map(str.strip,m.groups())
        if label in ROLES and name in index:
            yield *index[name],ROLES[label]

def scan(rows,items):
    index=people(items,rows)
    existing={r['url'].split('#')[0] for r in rows if not r['activity'].startswith('uoa-')}
    seen={(r['person_id'],r['activity'],r['role']) for r in rows}
    articles={}
    ok=0
    for url in ROOTS:
        raw=fetch(url)
        if not raw:
            print('::warning::Index unavailable: '+url);continue
        ok+=1
        for u in links(BeautifulSoup(raw,'html.parser'),url):
            if '/proboli_anakoinosis/' in u or '/proboli_ekdilosis/' in u or re.fullmatch('https://hub.uoa.gr/[^/?]{40,}/',u):
                articles[u]=None
    if not ok or not articles: raise RuntimeError('No article links available')
    def add(text,url,title,year,page=''):
        activity='uoa-'+hashlib.sha256(url.encode()).hexdigest()[:20]
        for pid,name,role in matches(text,index):
            key=(pid,activity,role)
            if key in seen:continue
            seen.add(key)
            rows.append(dict(person_id=pid,person=name,activity=activity,title=title,year=year,role=role,url=url+page))
    pdfs=set()
    readable=0
    for url in list(articles)[:55]:
        raw=fetch(url)
        if not raw:continue
        doc=BeautifulSoup(raw,'html.parser')
        head=doc.select_one('h1, .news-single h2, .entry-title')
        body=doc.select_one('.post_content, .news-single, .news-text-wrap, article')
        if not head or not body:continue
        readable+=1
        title=' '.join(head.stripped_strings)
        if not title or len(title)>350:continue
        years=set(re.findall(r'\b20[0-9]{2}\b',body.get_text(' ',strip=True)+' '+title))
        if len(years)!=1:continue
        year=years.pop()
        if url not in existing:
            for tag in body.select('p,li,tr,h3,h4'):
                add(tag.get_text(' ',strip=True),url,title,year)
        for u in links(body,url):
            if not u.lower().endswith('.pdf') or not re.search('program|synedr|conference|πρόγραμ',u,re.I):continue
            if u in existing or u in pdfs or len(pdfs)>=12:continue
            pdfs.add(u)
            pdf=fetch(u)
            if not pdf or not pdf.startswith(b'%PDF'):continue
            try:
                output=subprocess.run(['pdftotext','-layout','-','-'],input=pdf,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=25,check=True)
            except subprocess.SubprocessError:continue
            for n,page in enumerate(output.stdout.decode(errors='replace').split('\f'),1):
                add(page,u,title,year,'#page='+str(n))
    if not readable:raise RuntimeError('No readable articles')
    print(f'Read {readable} articles. Programme links: {len(pdfs)}')

if __name__=='__main__':
    path=Path('events.json')
    rows=json.loads(path.read_text(encoding='utf8'))
    before=len(rows)
    items=json.loads(fetch(BASE) or b'{}')['items']
    scan(rows,items)
    print(f'New roles: {len(rows)-before}')
    if len(rows)>before:
        path.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
