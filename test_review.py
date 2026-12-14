import sqlite3, unittest
from unittest.mock import patch
import review as r

def acc(id,name='Bellhaven Maplewood',parent='p',street='21 Oak Street',revenue=0,ar=0,**k):
    return dict(id=id,name=name,parent_id=parent,billing_street=street,billing_city='Maplewood',billing_state='OH',billing_zip='44280',care_type='Assisted Living',status='Active',lifetime_revenue=revenue,outstanding_ar=ar,**k)
F=dict(name='Bellhaven Maplewood',street='21 Oak St.',city='Maplewood',state='OH',zip='44280',care=['Assisted Living'],source=r.ORIGIN+'/communities/maplewood')
P=acc('p',r.PARENT+" (Parent Account)","")

class Fake:
    def __init__(self,rows):self.rows={r.ident(x):x.copy() for x in rows};self.writes=[]
    def get(self,id):return self.rows[id].copy()
    def accounts(self):return [x.copy() for x in self.rows.values()]
    def patch(self,id,data):self.writes.append(('patch',id,data.copy()));self.rows[id].update(data);return self.get(id)
    def create(self,data):
        self.writes.append(('create',data.copy()))
        self.rows['new']={'id':'new','lifetime_revenue':0,'outstanding_ar':0,**data}
        return self.get('new')

class TestReview(unittest.TestCase):
    def test_address(self): self.assertEqual(r.addr('21 Oak St.'),r.addr('21 Oak Street'))
    def test_directional_addresses(self):
        self.assertEqual(r.addr("1250 NW Franklin Street"),r.addr("1250 Northwest Franklin St"))
        self.assertEqual(r.addr("3313 Wilmington Pk"),r.addr("3313 Wilmington Pike"))
    def test_identical_zero_billing_duplicate(self):
        a=acc("a",street="21 Oak Street")
        b=acc("b",street="21 Oak St.")
        p,_=r.proposals([F],[P,a,b])
        self.assertEqual(len(p),1)
        self.assertEqual(p[0]["kind"],"duplicate")
        self.assertEqual(p[0]["id"],"a")
        self.assertEqual(p[0]["changes"]["duplicate_of_account"],"b")
    def test_no_change(self):
        p,g=r.proposals([F],[P,acc('a')]);self.assertFalse(p);self.assertEqual(g[0]['id'],'a')
    def test_ambiguous_no_write(self):
        p,_=r.proposals([F],[P,acc('a',street='25 Elm Street')])
        self.assertEqual(p[0]['kind'],'ambiguous');self.assertFalse(p[0]['safe'])
    def queue(self,crm,c):
        with patch.object(r,'scrape',return_value=[F]):r.scan(crm,c)
        return c.execute("SELECT key,status FROM queue ORDER BY rowid").fetchone()
    def test_create_is_explicit(self):
        c=r.connect(':memory:');crm=Fake([P]);key,st=self.queue(crm,c);self.assertEqual(st,'pending')
        self.assertEqual(crm.writes,[])
        r.approve(crm,c,key);self.assertEqual(crm.rows['new']['parent_id'],'p')
        self.queue(crm,c);self.assertEqual(c.execute("SELECT count(*) FROM queue WHERE status='pending'").fetchone()[0],0)
    def test_chow(self):
        c=r.connect(':memory:');old=acc('a',parent='other',revenue=10,ar=1);crm=Fake([P,old]);key,_=self.queue(crm,c)
        r.approve(crm,c,key)
        self.assertEqual(crm.rows['a'],dict(old,chow_current_account='new'))
        self.assertEqual(crm.rows['new']['parent_id'],'p')
        self.assertEqual(crm.rows['new']['lifetime_revenue'],0)
    def test_direct_reparent_with_no_ar(self):
        c=r.connect(':memory:');crm=Fake([P,acc('a',parent='other',revenue=10,ar=0)])
        key,_=self.queue(crm,c);r.approve(crm,c,key)
        self.assertEqual(crm.writes,[('patch','a',{'parent_id':'p'})])
    def test_rejected_not_reproposed(self):
        c=r.connect(':memory:');crm=Fake([P]);key,_=self.queue(crm,c);r.reject(c,key)
        self.assertEqual(self.queue(crm,c),(key,'rejected'));self.assertFalse(crm.writes)
    def test_stale_account_refuses_write(self):
        c=r.connect(':memory:');crm=Fake([P,acc('a',parent='other')]);key,_=self.queue(crm,c)
        crm.rows['a']['note']='Edited since scan'
        with self.assertRaisesRegex(RuntimeError,'changed since'):r.approve(crm,c,key)
        self.assertFalse(crm.writes)
    def test_listing_status_only(self):
        c=r.connect(':memory:');crm=Fake([P,acc('a')])
        other=dict(F,name="New site",street="77 Other Road",source=F["source"]+"-two")
        with patch.object(r,'scrape',return_value=[other]):r.scan(crm,c)
        key=next(key for key, proposal in c.execute("SELECT key,proposal FROM queue") if r.json.loads(proposal)["kind"]=="not_listed");r.approve(crm,c,key)
        self.assertEqual(crm.rows['a']['status'],'Needs Review');self.assertEqual(crm.rows['a']['parent_id'],'p')
    def test_duplicate_preserves_survivor(self):
        c=r.connect(':memory:');crm=Fake([P,acc('a'),acc('b',name='Bellhaven Maplewood Copy')]);key,_=self.queue(crm,c)
        r.approve(crm,c,key);self.assertEqual(crm.rows['b']['duplicate_of_account'],'a')
        self.assertEqual(crm.rows['b']['status'],'Inactive');self.assertEqual(crm.rows['a']['status'],'Active')
    def test_review_html(self):
        c=r.connect(':memory:');crm=Fake([P]);self.queue(crm,c)
        b=r.render(c,'fake-nonce','')
        self.assertIn(b'Approve and write',b);self.assertIn(b'Reject',b);self.assertIn(b'Scan (read only)',b)
    def test_client_pagination(self):
        c=r.CRM('test-token')
        with patch.object(c,'call',side_effect=[{"accounts":[acc(str(i)) for i in range(50)],"total":51},{"accounts":[acc('50')],"total":51}]):
            self.assertEqual(len(c.accounts()),51)
if __name__=='__main__':unittest.main()
