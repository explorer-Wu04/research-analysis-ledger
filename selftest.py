"""Local synthetic integration checks. No formal results are embedded."""
from pathlib import Path
import csv, json, math, sqlite3, statistics, tempfile
from contextlib import closing
import ledger as L

here=Path(__file__).resolve().parent
demo=here/"example"
def exercise(base):
    cfg=L.read(demo/"plan.json")
    out=base/"demo"
    L.run(demo,demo/"plan.json",out)
    L.check(out)
    r=L.read(out/"run.json")
    assert r["case_id"]=="demo" and r["quality"]["kept"]==6
    assert [x["mean"] for x in r["summary"][:3]]==[4000,2000,6000]
    assert math.isclose(r["tests"][0]["statistic"],-4/math.sqrt(5/3))
    assert L.read(out/"members.json")["S1"]==[1,2,3,5,6,7]
    assert len(r["figures"])==2
    with (demo/"measurements.csv").open(encoding="utf8") as fp:
        simple=statistics.mean(1000*float(v["reading"]) for v in csv.DictReader(fp)
                  if v["batch"] and v["reading"].isdigit())
    print("Simple valid-only vs declared rules:",simple,r["summary"][0]["mean"])
    assert math.isclose(simple,27000/7)
    def reject(fn,kind):
        try:
            fn()
        except kind:
            return
        raise AssertionError("expected rejection")
    L.save(out/"bindings.json",{"mean_mg":["summary",0,"mean"]})
    draft=L.read(out/"result.json")
    L.save(out/"result.json",dict(draft,mean_mg=4001))
    reject(lambda:L.check(out),ValueError)
    L.save(out/"result.json",dict(draft,mean_mg=4000))
    L.check(out)
    (out/"clean.csv").write_text((out/"clean.csv").read_text().replace("1000.0","1111.0"),encoding="utf8")
    reject(lambda:L.check(out),ValueError)
    src=base/"src"
    src.mkdir()
    rows=[(i%3,i%11,i%17) for i in range(1030)]
    with (src/"data.tsv").open("w",newline="",encoding="utf8") as fp:
        csv.writer(fp,delimiter="\t").writerows([["g","x","y"]]+rows)
    with closing(sqlite3.connect(src/"test.db")) as db:
        db.execute("create table obs(g int,x real,y int)")
        db.executemany("insert into obs values(?,?,?)",rows)
        db.commit()
    keys=["g","x","y"]
    queries=[dict(file="test.db",sql=sql,compare_raw=keys) for sql in
             ["select * from obs order by y","select g,case rowid when 1 then 8 else x end x,y from obs"]]
    queries+= [dict(file="test.db",sql="select absent from obs"),
               dict(file="test.db",sql="select * from obs where g=?",params=[9]),
               dict(file="absent.db",sql="select * from obs")]
    plan=dict(case_id="test",question="synthetic",file="data.tsv",group="g",numeric=["x","y"],
              test="anova",queries=queries,pairs=[["x","y"]],plots=["x"])
    def go(p,name):
        L.save(base/"plan.json",p)
        dest=base/name
        L.run(src,base/"plan.json",dest)
        L.check(dest)
        return L.read(dest/"run.json")
    a=go(plan,"first")
    assert a["quality"]["kept"]==1030 and a["quality"]["duplicate_excess"]>0
    assert [q["status"] for q in a["queries"]]==["ok","mismatch","failed","empty","failed"]
    assert a["queries"][1]["only_query"]==a["queries"][1]["only_input"]==1
    b=go(dict(plan,file="test.db",sql="select * from obs order by rowid",queries=[],test="kruskal"),"second")
    assert [v["mean"] for v in a["summary"]]==[v["mean"] for v in b["summary"]]
    assert L.digest(base/"first"/"figure1.csv")==L.digest(base/"second"/"figure1.csv")
    for name,content,error in [("empty",b"x,y\n",ValueError),("bad",b"\xff",UnicodeDecodeError),
                                ("field",b"x,z\n1,2\n",KeyError),("width",b"x,y\n1\n",ValueError)]:
        (src/"broken.csv").write_bytes(content)
        reject(lambda:go(dict(plan,file="broken.csv"),name),error)
        assert L.read(base/name/"run.json")["status"]=="failed"
    (src/"flat.csv").write_text("x,y\n1,NA\n1,1\n1,2\n1,3\n1,80\n",encoding="utf8")
    flat=go(dict(case_id="flat",question="constant",file="flat.csv",numeric=["x","y"],missing=["NA"],
            impute={"y":"median"},pairs=[["x","y"]],plots=["y"]),"flat")
    assert flat["quality"]["iqr"]["y"]["flagged"]==1
    assert flat["correlations"][0]["reason"] and flat["summary"][1]["median"]==2.5
    print("PASS: sample, provenance, drift detection, SQL, group tests, errors, imputation and constant input")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder))
