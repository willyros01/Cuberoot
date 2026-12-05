#!/usr/bin/env python3
"""READ-ONLY FIDUNIO database health check (5 Dec 2026): Firestore requests by
result code and document reads/writes, hour by hour, last 24 h. Prints to the log only."""
import datetime as dt, json, os, urllib.parse, urllib.request
T=os.environ.get("GCP_ACCESS_TOKEN","").strip(); P="fidunio-fef13"
end=dt.datetime.now(dt.timezone.utc).replace(second=0,microsecond=0); start=end-dt.timedelta(hours=24)
F="%Y-%m-%dT%H:%M:%SZ"
def q(metric,resource,group,period="3600s"):
    p={"filter":f'metric.type="{metric}" AND resource.type="{resource}"',"interval.startTime":start.strftime(F),"interval.endTime":end.strftime(F),
       "aggregation.alignmentPeriod":period,"aggregation.perSeriesAligner":"ALIGN_SUM","aggregation.crossSeriesReducer":"REDUCE_SUM","pageSize":"1000"}
    if group: p["aggregation.groupByFields"]=group
    req=urllib.request.Request(f"https://monitoring.googleapis.com/v3/projects/{P}/timeSeries?"+urllib.parse.urlencode(p,doseq=True),headers={"Authorization":"Bearer "+T})
    try:
        with urllib.request.urlopen(req,timeout=60) as r: d=json.load(r)
    except urllib.error.HTTPError as e: print("  read refused",e.code,e.read()[:200]); return
    for s in d.get("timeSeries",[]):
        lab={**s.get("metric",{}).get("labels",{}),**s.get("resource",{}).get("labels",{})}
        key=" ".join(f"{k}={v}" for k,v in sorted(lab.items()) if k not in ("project_id","location","database_id"))
        for pt in sorted(s.get("points",[]),key=lambda x:x["interval"]["endTime"]):
            v=pt["value"]; x=v.get("int64Value",v.get("doubleValue",0))
            t=dt.datetime.strptime(pt["interval"]["endTime"][:19],"%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)-dt.timedelta(hours=5)
            print(f"  {t:%b %d %H:%M} Toronto | {key} | {x}")
print("==== Firestore requests by result (last 24 h, hourly) ====")
q("firestore.googleapis.com/api/request_count","firestore_instance",["metric.label.response_code","metric.label.api_method"])
print("==== Firestore API calls seen by Google (quota / errors) ====")
q("serviceruntime.googleapis.com/api/request_count","consumed_api",["metric.label.response_code","resource.label.method"])
for m in ("read_count","write_count","delete_count"):
    print(f"==== document {m} per hour ====")
    q("firestore.googleapis.com/document/"+m,"firestore_instance",[])
print("==== snapshot listeners / active connections ====")
q("firestore.googleapis.com/network/active_connections","firestore_instance",[],"3600s")
