"""Example only. Replace the mapping and interpretation for each new contract."""
import json, sys
from pathlib import Path
out=Path(sys.argv[1])
def load(name):
    return json.loads((out/name).read_text(encoding="utf8"))
r=load("run.json")
a=load("result.json")
row=next(x for x in r["summary"] if x["field"]=="mass" and x["scope"]=="overall")
a["mean_mg"]=row["mean"]
(out/"bindings.json").write_text(json.dumps({"mean_mg":["summary",r["summary"].index(row),"mean"]}),encoding="utf8")
a["uncertainty"]=r["uncertainty"]+["Example only. Three observations per batch. Normality uncertain."]
a["status"]="partial" if r["uncertainty"] else "ok"
a["evidence"]=["summary.csv#"+row["id"],"members.json","changes.csv","report.md"]
(out/"result.json").write_text(json.dumps(a,ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf8")
