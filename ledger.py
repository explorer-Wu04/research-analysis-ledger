"""Research analysis ledger. All source paths below the input directory."""
import argparse, csv, hashlib, json, math, platform, shutil, sqlite3, time
from collections import Counter
from contextlib import closing
from pathlib import Path



VERSION = "1.0.0"


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def safe(x):
    if isinstance(x, dict):
        return {str(k): safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [safe(v) for v in x]
    if hasattr(x, "item"):
        x = x.item()
    return None if isinstance(x, float) and not math.isfinite(x) else x


def save(p, x):
    temp = p.with_suffix(".tmp")
    temp.write_text(json.dumps(safe(x), indent=2, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf8")
    temp.replace(p)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def source(root, name):
    p = (root / name).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError("Outside input: "+str(name))
    if not p.is_file():
        raise FileNotFoundError(str(p))
    return p


def connect(p):
    db = sqlite3.connect(p.resolve().as_uri()+"?mode=ro", uri=True, timeout=3)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    until = time.monotonic()+20
    db.set_progress_handler(lambda: int(time.monotonic() > until), 5000)
    db.set_authorizer(lambda action, *args: sqlite3.SQLITE_DENY if action in
                      (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH) else sqlite3.SQLITE_OK)
    return db


def quote(s):
    return '"'+s.replace('"', '""')+'"'


def schema(db):
    return {n: dict(ddl=sql, fields=db.execute("PRAGMA table_info("+quote(n)+")").fetchall(),
                    count=db.execute("SELECT count(*) FROM "+quote(n)).fetchone()[0])
            for n, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def scan(root):
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        print(p.relative_to(root), p.stat().st_size, digest(p))
        try:
            with p.open("rb") as f:
                magic = f.read(16)
            if magic.startswith(b"SQLite format 3"):
                with closing(connect(p)) as db:
                    print(json.dumps(schema(db), ensure_ascii=False))
            elif p.suffix.lower() in (".xlsx", ".xls"):
                import pandas as pd
                with pd.ExcelFile(p) as book:
                    for name in book.sheet_names:
                        print(name, book.parse(name, header=None, nrows=3).to_string(index=False))
            elif p.suffix.lower() in (".md", ".txt", ".yaml", ".csv", ".tsv", ".data", ".json", ".sql"):
                with p.open(encoding="utf-8-sig") as f:
                    print(f.read(16000 if p.name in ("case.json","task.md") else 600))
        except Exception as e:
            print("INSPECT MANUALLY", repr(e))


def load_table(p, c):
    names = c.get("names")
    if "sql" in c:
        with closing(connect(p)) as db:
            frame = pd.read_sql_query(c["sql"], db, params=c.get("params", []))
    elif p.suffix.lower() in (".xlsx", ".xls"):
        frame = pd.read_excel(p, header=None, sheet_name=c.get("sheet", 0), dtype=str, na_filter=False,
                              skiprows=c.get("skiprows", 0))
        if not names:
            names = frame.iloc[0].tolist()
            frame = frame.iloc[1:].copy()
        frame.columns = names
    else:
        with p.open(newline="", encoding=c.get("encoding","utf-8-sig")) as f:
            rows = csv.reader(f, delimiter=c.get("sep", "\t" if p.suffix.lower()==".tsv" else ","), strict=True)
            for _ in range(c.get("skiprows",0)):
                next(rows)
            names = names or next(rows, [])
            data = []
            for i, row in enumerate(rows, 1):
                if row and len(row) != len(names):
                    raise ValueError(f"record {i}, expected {len(names)} fields, got {len(row)}")
                data.append(row or [""]*len(names))
            frame = pd.DataFrame(data, columns=names)
    if frame.empty:
        raise ValueError("empty table or query")
    if not frame.columns.is_unique or any(not str(k).strip() for k in frame):
        raise ValueError("duplicate or blank column name")
    return frame.reset_index(drop=True)


def profile(frame):
    result = {}
    for k, s in frame.items():
        result[k] = dict(dtype=str(s.dtype), missing=int(s.isna().sum()), distinct=s.nunique(),
                         empty_text=int(s.map(lambda v: isinstance(v,str) and not v.strip()).sum()))
        if pd.api.types.is_numeric_dtype(s) and s.count():
            result[k].update(mean=s.mean(), minimum=s.min(), maximum=s.max())
    return result


def clean(raw, c, out, r):
    f = raw.rename(columns=c.get("rename", {})).copy()
    nums = c["numeric"]
    group = c.get("group")
    need = set(nums+c.get("required",[])+c.get("key",[])+([group] if group else []))
    if not nums or len(set(nums))!=len(nums) or not f.columns.is_unique or "_row" in f or group in nums:
        raise ValueError("check numeric, group, renamed fields and reserved _row")
    if set(c.get("rename",{}))-set(raw) or need-set(f):
        raise KeyError((set(c.get("rename",{}))-set(raw), need-set(f)))
    for name in ["scale","bounds","units","impute"]:
        if set(c.get(name,{}))-set(nums):
            raise KeyError(name+" requires declared numeric fields")
    events, stages = [], []
    f.insert(0,"_row",range(1,len(f)+1))
    def log(indices, key, rule, action, value=None):
        for i in indices:
            before = f.at[i,key] if key else None
            events.append([i+1,key,rule,action,before,value if action=="replace" else before])
    def stage(name):
        stages.append(dict(step=name,n=len(f),profile=profile(f)))
        save(out/"stages.json",stages)
        pd.DataFrame(events, columns=["_row","field","reason","action","before","after"]).to_csv(out/"changes.csv",index=False)
    stage("import")
    for k in list(f.columns)[1:]:
        s = f[k]
        markers = c.get("missing_by_field",{}).get(k,c.get("missing",[""]))
        mask = s.isna()|s.isin(markers)
        log(s[mask].index,k,"missing","replace")
        f[k] = s.mask(mask)
        if k in nums:
            x = pd.to_numeric(f[k],errors="coerce").astype(float)
            bad = ~mask & ~np.isfinite(x)
            log(f.index[bad],k,"non_numeric_or_nonfinite","replace")
            if bad.any():
                r["uncertainty"].append(f"{k}: {bad.sum()} invalid numeric cells set null; review changes.csv")
            x = x.where(np.isfinite(x))
            factor = c.get("scale",{}).get(k,1)
            if factor!=1:
                if not math.isfinite(factor) or factor==0:
                    raise ValueError("bad scale")
                for i in x.dropna().index:
                    log([i],k,"scale * "+str(factor),"replace",x.at[i]*factor)
                x = x*factor
                if np.isinf(x).any():
                    raise ValueError("overflow after scaling")
            f[k] = x
        if k in c.get("recode",{}):
            if k in nums:
                raise ValueError("recode is categorical")
            for i,v in f[k].dropna().items():
                if str(v) in c["recode"][k]:
                    nv=c["recode"][k][str(v)]
                    log([i],k,"recode","replace",nv)
                    f.at[i,k]=nv
    stage("typed")
    cols = list(f.columns)[1:]
    dup = raw.duplicated()
    r["quality"] = dict(duplicate_excess=int(dup.sum()), duplicate_members=int(raw.duplicated(keep=False).sum()),
                        typed_duplicate_excess=int(f.duplicated(cols).sum()))
    log(f.index[dup],"","identical_source_record","exclude" if c.get("dedup") else "retain")
    if c.get("dedup"):
        f = f.loc[~dup].copy()
    if c.get("key"):
        conflict = f.duplicated(c["key"],keep=False)|f[c["key"]].isna().any(axis=1)
        log(f.index[conflict],"","key_collision_or_null","review")
        if conflict.any():
            r["uncertainty"].append(f"{conflict.sum()} rows with repeated/null keys retained; resolve before inference")
    stage("duplicates")
    for k,(lo,hi) in c.get("bounds",{}).items():
        bad = f[k].notna() & ~f[k].between(lo,hi)
        log(f.index[bad],k,"outside_bounds","replace")
        f.loc[bad,k] = np.nan
    stage("valid_range")
    for k,method in c.get("impute",{}).items():
        if method not in ("median","mean"):
            raise ValueError("imputation must be median or mean")
        val = getattr(f[k],method)()
        if pd.isna(val):
            raise ValueError("no valid values for imputation")
        log(f.index[f[k].isna()],k,method,"replace",val)
        f[k]=f[k].fillna(val)
    if c.get("required"):
        bad=f[c["required"]].isna().any(axis=1)
        log(f.index[bad],"","required_null","exclude")
        f=f.loc[~bad].copy()
    stage("eligible")
    if f.empty:
        raise ValueError("no eligible rows")
    fences={}
    for k in nums:
        q1,q3=f[k].quantile([.25,.75])
        lo,hi=q1-1.5*(q3-q1),q3+1.5*(q3-q1)
        flagged=f[k].notna() & ~f[k].between(lo,hi)
        log(f.index[flagged],k,"global_1.5_IQR","retain")
        fences[k]=dict(lower=lo,upper=hi,flagged=flagged.sum())
    stage("flag_only")
    r["quality"].update(iqr=fences,raw=len(raw),kept=len(f),excluded=len(raw)-len(f),events=len(events))
    if group and f[group].isna().any():
        r["uncertainty"].append("Null groups used only in overall summaries")
    if not f[nums].count().all():
        r["uncertainty"].append("At least one measure has no usable values")
    f.to_csv(out/"clean.csv",index=False)
    return f


def analyze(f,c,out,r):
    g=c.get("group")
    groups=list(f.groupby(g,sort=False,observed=True)) if g else []
    stats_rows,tests,correlations=[],[],[]
    traces={}
    for k in c["numeric"]:
        arrays=[]
        for j,(label,part) in enumerate([(None,f)]+groups):
            s=part[k].dropna()
            n=len(s)
            mid,sd=s.mean(),s.std(ddof=1)
            delta=st.t.ppf(.975,n-1)*sd/math.sqrt(n) if n>1 else np.nan
            ref=f"S{len(stats_rows)+1}"
            traces[ref]=part.loc[s.index,"_row"].tolist()
            row=dict(id=ref,field=k,unit=c.get("units",{}).get(k,""),scope="group" if j else "overall",
                     group=label,total=len(part),n=n,missing=len(part)-n,mean=mid,sd=sd,
                     min=s.min(),q1=s.quantile(.25),median=s.median(),q3=s.quantile(.75),max=s.max(),
                     mean_ci95_low=mid-delta,mean_ci95_high=mid+delta)
            if j and c.get("test"):
                arrays.append(s.to_numpy())
                row["shapiro_p"]=st.shapiro(s).pvalue if 3<=n<=5000 and s.nunique()>1 else None
            stats_rows.append(row)
        if c.get("test"):
            method=c["test"]
            t=dict(field=k,method=method,order=[a for a,b in groups],sizes=list(map(len,arrays)))
            if len(arrays)<2 or min(t["sizes"])<2 or any(np.ptp(a)==0 for a in arrays):
                t["reason"]="insufficient groups, sample size or within-group variation"
                r["uncertainty"].append(k+": "+t["reason"])
            else:
                t["levene_median_p"]=st.levene(*arrays,center="median").pvalue
                if method=="welch" and len(arrays)==2:
                    a,b=arrays
                    va,vb=[np.var(x,ddof=1)/len(x) for x in arrays]
                    df=(va+vb)**2/(va**2/(len(a)-1)+vb**2/(len(b)-1))
                    diff=a.mean()-b.mean()
                    half=st.t.ppf(.975,df)*math.sqrt(va+vb)
                    stat,p=st.ttest_ind(a,b,equal_var=False)
                    t.update(df=df,mean_difference=diff,ci95=[diff-half,diff+half])
                elif method=="anova":
                    stat,p=st.f_oneway(*arrays)
                    n=sum(t["sizes"])
                    t.update(df=[len(arrays)-1,n-len(arrays)],
                             eta_squared=stat*(len(arrays)-1)/(stat*(len(arrays)-1)+n-len(arrays)))
                elif method=="kruskal":
                    stat,p=st.kruskal(*arrays)
                    if min(t["sizes"])<5:
                        r["uncertainty"].append(k+": small groups; asymptotic p may be unreliable")
                else:
                    raise ValueError("test: welch (2 groups), anova or kruskal")
                t.update(statistic=stat,p=p)
            tests.append(t)
    for x,y in c.get("pairs",[]):
        if x==y or not {x,y} <= set(c["numeric"]):
            raise ValueError("pairs must be distinct numeric measures")
        part=f[[x,y]].dropna()
        ref="C"+str(len(correlations)+1)
        traces[ref]=f.loc[part.index,"_row"].tolist()
        entry=dict(id=ref,x=x,y=y,n=len(part),excluded=len(f)-len(part))
        if len(part)>=3 and part.nunique().min()>1:
            for method,fn in (("pearson",st.pearsonr),("spearman",st.spearmanr)):
                coef,p=fn(part[x],part[y])
                entry[method]=dict(coefficient=coef,p=p)
        else:
            entry["reason"]="n<3 or constant field"
            r["uncertainty"].append(ref+": "+entry["reason"])
        correlations.append(entry)
    for family in [tests,[e[m] for e in correlations for m in ("pearson","spearman") if m in e]]:
        ordered=sorted([e for e in family if "p" in e and math.isfinite(e["p"])],key=lambda e:e["p"])
        prev=0
        for j,e in enumerate(ordered):
            prev=max(prev,min(1,(len(ordered)-j)*e["p"]))
            e["p_holm"]=prev
    save(out/"members.json",traces)
    pd.DataFrame(stats_rows).to_csv(out/"summary.csv",index=False)
    r.update(summary=stats_rows,tests=tests,correlations=correlations)
    save(out/"statistics.json",dict(summary=stats_rows,tests=tests,correlations=correlations))


def query(root,c,out,r,raw):
    r["queries"]=[]
    for j,q in enumerate(c.get("queries",[]),1):
        name=f"query{j}"
        record=dict(id=name,source=q["file"],sql=q["sql"],params=q.get("params",[]))
        r["queries"].append(record)
        (out/(name+".sql")).write_text(q["sql"],encoding="utf8")
        try:
            with closing(connect(source(root,q["file"]))) as db:
                save(out/(name+"_schema.json"),schema(db))
                a=pd.read_sql_query(q["sql"],db,params=record["params"])
            if not a.columns.is_unique:
                raise ValueError("use unique SQL aliases")
            a.to_csv(out/(name+".csv"),index=False)
            record.update(rows=len(a),preview=a.head(8).to_dict("records"),status="ok" if len(a) else "empty")
            if not len(a):
                r["uncertainty"].append(name+": zero rows; check filters")
            if q.get("compare_raw"):
                keys=q["compare_raw"]
                def bag(df):
                    def norm(k,v):
                        if pd.isna(v) or v in c.get("missing_by_field",{}).get(k,c.get("missing",[""])):
                            return None
                        if c.get("rename",{}).get(k,k) in c["numeric"]:
                            from decimal import Decimal
                            return Decimal(str(v))
                        return str(v)
                    return Counter(tuple(norm(k,v) for k,v in zip(keys,row))
                                   for row in df[keys].itertuples(index=False,name=None))
                left,right=bag(raw),bag(a)
                record.update(only_input=sum((left-right).values()),only_query=sum((right-left).values()))
                if left!=right:
                    record["status"]="mismatch"
                    r["uncertainty"].append(name+": inputs disagree; check granularity, keys, version and precision")
                    save(out/(name+"_diff.json"),{k:[dict(values=list(map(str,row)),multiplicity=n) for row,n in bag.items()]
                        for k,bag in (("only_input",left-right),("only_query",right-left))})
        except Exception as e:
            record.update(status="failed",error=repr(e))
            r["uncertainty"].append(name+": "+repr(e))
        save(out/"queries.json",r["queries"])


def draw(f,c,out,r):
    import matplotlib as mpl
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    r["versions"]["matplotlib"]=mpl.__version__
    g=c.get("group")
    def label(k):
        return c.get("labels",{}).get(k,k)+(" ("+c["units"][k]+")" if c.get("units",{}).get(k) else "")
    r["figures"]=[]
    for j,spec in enumerate(c.get("plots",[c["numeric"][0]]),1):
        fig,ax=plt.subplots(figsize=(8,4.8),layout="constrained")
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y",alpha=.23)
        name="figure"+str(j)
        if isinstance(spec,list):
            x,y=spec
            a=f[["_row",x,y]+([g] if g else [])].dropna()
            for key,b in (a.groupby(g,sort=False,observed=True) if g else [(None,a)]):
                ax.scatter(b[x],b[y],label=str(key),alpha=.65,s=19)
            if g:
                ax.legend(title=g,frameon=False)
            ax.set(xlabel=label(x),ylabel=label(y))
            caption="Scatter, complete records"
        elif g:
            a=f[["_row",g,spec]].dropna()
            parts=list(a.groupby(g,sort=False,observed=True))
            if not parts or len(parts)>24:
                plt.close(fig)
                raise ValueError("choose a meaningful group of 1–24 categories")
            ax.boxplot([b[spec] for key,b in parts],whis=1.5,showfliers=False,
                       medianprops={"color":"#b74d12","linewidth":2})
            rng=np.random.default_rng(42)
            a=a.copy()
            for i,(key,b) in enumerate(parts,1):
                pos=i+rng.uniform(-.14,.14,len(b))
                a.loc[b.index,"jitter_x"]=pos
                ax.scatter(pos,b[spec],color="#136982",s=11,alpha=.36)
            ax.set_xticks(range(1,len(parts)+1),[str(k)+"\nn="+str(len(b)) for k,b in parts],rotation=30 if len(parts)>5 else 0)
            ax.set(xlabel=label(g),ylabel=label(spec))
            caption="Median, quartiles and 1.5 IQR whiskers; dots include extremes"
        else:
            a=f[["_row",spec]].dropna()
            counts,edges,_=ax.hist(a[spec],bins="auto",color="#136982",edgecolor="white")
            save(out/(name+"_bins.json"),dict(edges=edges.tolist(),counts=counts.tolist()))
            ax.set(xlabel=label(spec),ylabel="Count")
            caption="Histogram, final bin closed on right"
        if a.empty:
            plt.close(fig)
            raise ValueError(name+": no complete rows")
        a.to_csv(out/(name+".csv"),index=False)
        ax.set_title(caption+"  ·  n="+str(len(a)),loc="left",fontsize=11,pad=12)
        fig.savefig(out/(name+".png"),dpi=160,bbox_inches="tight")
        plt.close(fig)
        r["figures"].append(dict(file=name+".png",data=name+".csv",n=len(a),caption=caption,spec=spec))



def report(out,r):
    def fmt(v):
        return "—" if v is None else f"{v:.6g}" if isinstance(v,float) else str(v).replace("|","\\|")
    lines=["# Analysis · "+str(r["case_id"]), "", r["question"], "",
           "Source: "+r["source"]+" · rules in plan.json · _row = 1-based source record after header/skip or SQL order.",
           "", "## Population", "", json.dumps(r["quality"],ensure_ascii=False), "",
           "## Estimates", "", "Ref | Variable | Unit | Group | Valid / total | Mean | SD | Median | Q1 | Q3 | Mean 95% CI",
           "---|---|---|---|---:|---:|---:|---:|---:|---:|---:"]
    for a in r["summary"]:
        lines.append(" | ".join(map(fmt,[a["id"],a["field"],a["unit"],a["group"] if a["scope"]=="group" else "All",
                  f'{a["n"]}/{a["total"]}',a["mean"],a["sd"],a["median"],a["q1"],a["q3"],
                  fmt(a["mean_ci95_low"])+" to "+fmt(a["mean_ci95_high"])])))
    lines+=["","Sample SD, linear quantiles, pointwise t intervals under independent sampling and approximately normal means. "
            "Rows in members.json. Group analyses omit null groups. Correlations use pairwise complete rows. "
            "Holm adjustment within group tests and separately across correlation tests. Association alone cannot establish causality."]
    for k in ("tests","correlations","queries"):
        if r.get(k):
            lines.extend(["","## "+k,"","~~~json",json.dumps(r[k],ensure_ascii=False,indent=2),"~~~"])
    for fig in r.get("figures",[]):
        lines+=["",f'![{fig["caption"]}]({fig["file"]})',f'Source [{fig["data"]}]({fig["data"]}) · n={fig["n"]}']
    lines+=["","## Limits and review","",*["- "+s for s in r["uncertainty"]], "",
            "See changes.csv, stages.json and run.json for exclusions, transformations, versions and checkpoints."]
    (out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf8")


def contract_fields(contract):
    if isinstance(contract,list):
        fields=contract
    elif isinstance(contract,dict):
        fields=contract.get("required_fields",contract.get("required",contract.get("fields",contract.get("properties",contract))))
        if isinstance(fields,dict):
            return list(fields)
    else:
        return []
    if not isinstance(fields,list):
        return []
    return [k if isinstance(k,str) else k.get("name",k.get("field")) for k in fields if isinstance(k,(dict,str))]


def run(root,plan,out):
    start=time.monotonic()
    out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("use a fresh output directory; preserve prior checkpoint")
    case=read(root/"case.json") if (root/"case.json").exists() else {}
    keys=[k for k in contract_fields(case.get("output_contract")) if k]
    r=dict(case_id=case.get("case_id"),status="partial",versions=dict(ledger=VERSION,python=platform.python_version(),
           sqlite=sqlite3.sqlite_version),sources=[],uncertainty=[],steps=[])
    def checkpoint(step):
        r["steps"].append(dict(step=step,elapsed_s=round(time.monotonic()-start,4)))
        save(out/"run.json",r)
        draft={k:None for k in keys}
        draft.update(case_id=r["case_id"],status="partial",sources=r["sources"],uncertainty=r["uncertainty"],
                     evidence="run.json",change_records="changes.csv" if (out/"changes.csv").exists() else None)
        save(out/"result.json",draft)
    checkpoint("start")
    step="plan"
    try:
        c=read(plan)
        if r["case_id"] is None:
            r["case_id"]=c["case_id"]
        r.update(source=c["file"],question=c["question"])
        save(out/"plan.json",c)
        shutil.copyfile(__file__,out/"ledger.py")
        step="inputs"
        snap=out/"snapshot"
        for name in dict.fromkeys([c["file"]]+[q["file"] for q in c.get("queries",[])]+
                    c.get("evidence",[])+[p for p in ["case.json","task.md"] if (root/p).is_file()]):
            try:
                p=source(root,name)
            except FileNotFoundError:
                if name==c["file"]:
                    raise
                r["uncertainty"].append("Missing material: "+name)
                continue
            target=snap/p.relative_to(root.resolve())
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,target)
            r["sources"].append(dict(path=name,sha256=digest(target),bytes=p.stat().st_size))
        checkpoint("snapshot")
        if "sql" in c:
            with closing(connect(source(snap,c["file"]))) as db:
                save(out/"schema.json",schema(db))
            (out/"source.sql").write_text(c["sql"],encoding="utf8")
        step="dependencies"
        global np,pd,st
        import numpy as np, pandas as pd, scipy, scipy.stats as st
        r["versions"].update(numpy=np.__version__,pandas=pd.__version__,scipy=scipy.__version__)
        step="import"
        raw=load_table(source(snap,c["file"]),c)
        raw.to_csv(out/"raw.csv",index=False)
        checkpoint("import")
        step="clean"
        f=clean(raw,c,out,r)
        checkpoint(step)
        step="analysis"
        analyze(f,c,out,r)
        checkpoint(step)
        step="queries"
        query(snap,c,out,r,raw)
        checkpoint(step)
        step="figures"
        try:
            draw(f,c,out,r)
        except Exception as e:
            r["uncertainty"].append("Plot failed: "+repr(e))
        checkpoint(step)
        step="report"
        report(out,safe(r))
        r["status"]="review" if r["uncertainty"] else "computed"
        checkpoint(step)
        print(r["status"],"quality",safe(r["quality"]),"review",r["uncertainty"],"contract candidates",keys)
    except Exception as e:
        r["status"]="failed"
        r["uncertainty"].append(f"{step}: {type(e).__name__}: {e}")
        checkpoint("failure:"+step)
        raise


def check(out):
    import statistics
    r=read(out/"run.json")
    result=read(out/"result.json")
    def expect(test,msg):
        if not test:
            raise ValueError(msg)
    expect(result["case_id"]==r["case_id"],"wrong case_id")
    for s in r["sources"]:
        expect(digest(source(out/"snapshot",s["path"]))==s["sha256"],"input hash mismatch")
    def rows(name):
        with (out/name).open(encoding="utf8",newline="") as f:
            return list(csv.DictReader(f))
    if "quality" in r:
        data=rows("clean.csv")
        ids={int(x["_row"]):x for x in data}
        excluded=[int(x["_row"]) for x in rows("changes.csv") if x["action"]=="exclude"]
        q=r["quality"]
        expect(len(ids)==len(data)==q["kept"] and len(excluded)==q["excluded"] and
               set(ids).union(excluded)==set(range(1,q["raw"]+1)),"row conservation")
        if (out/"statistics.json").exists():
            traces=read(out/"members.json")
            g=read(out/"plan.json").get("group")
            csvstats=rows("summary.csv")
            expect(len(csvstats)==len(r["summary"]),"summary length")
            for line,a in zip(csvstats,r["summary"]):
                k=a["field"]
                wanted=[i for i,v in ids.items() if v[k]!="" and (a["scope"]=="overall" or v[g]==str(a["group"]))]
                expect(wanted==traces[a["id"]] and len(wanted)==a["n"],"membership "+a["id"])
                vals=[float(ids[i][k]) for i in wanted]
                if vals:
                    for field,fn in (("mean",statistics.mean),("median",statistics.median),("sd",statistics.stdev)):
                        if field=="sd" and len(vals)<2:
                            continue
                        for value in [a[field],line[field]]:
                            expect(math.isclose(fn(vals),float(value),rel_tol=1e-9,abs_tol=1e-10),field+" "+a["id"])
            for fig in r.get("figures",[]):
                points=rows(fig["data"])
                cols=fig["spec"] if isinstance(fig["spec"],list) else [fig["spec"]]
                cols=cols+([g] if g else [])
                expect(len(points)==fig["n"] and (out/fig["file"]).stat().st_size>100,"plot size")
                expect([int(v["_row"]) for v in points]==[i for i,v in ids.items() if all(v[k]!="" for k in cols)],"plot membership")
                for point in points:
                    expect(all(point[k]==ids[int(point["_row"])][k] for k in cols),"plot value")
    casefile=out/"snapshot"/"case.json"
    if casefile.exists():
        case=read(casefile)
        expect(case.get("case_id",r["case_id"])==result["case_id"],"case mismatch")
        keys=contract_fields(case.get("output_contract"))
        unresolved=[k for k in keys if k and result.get(k) is None]
        print("Check contract manually. Missing or null candidates:",unresolved)
        if result.get("status") in ("ok","success","complete","completed") and unresolved:
            print("REVIEW possible incomplete fields before delivery")
    if (out/"bindings.json").exists():
        for result_path,run_path in read(out/"bindings.json").items():
            def lookup(obj,path):
                for part in path:
                    obj=obj[part]
                return obj
            expect(lookup(result,result_path.split("."))==lookup(r,run_path),"result drift: "+result_path)
    print("Checked available evidence; run:",r["status"],"result:",result.get("status"),"issues:",r["uncertainty"])
    save(out/"checksums.json",{p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                               if p.is_file() and p!=out/"checksums.json" and "__pycache__" not in p.parts})


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("mode",choices=["scan","run","check"])
    ap.add_argument("--root",type=Path,default=Path("/input"))
    ap.add_argument("--plan",type=Path,default=Path("/app/work/plan.json"))
    ap.add_argument("--out",type=Path,default=Path("/app/output"))
    args=ap.parse_args()
    if args.mode=="scan":
        scan(args.root)
    elif args.mode=="run":
        run(args.root,args.plan,args.out)
    else:
        check(args.out)


