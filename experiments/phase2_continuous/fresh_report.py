"""Offline Fresh Sender lifecycle, layer and matched-group reports."""
from __future__ import annotations
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"besu26_layertrace"))
from audit import replay
sys.path.pop(0)
from metrics import jsonl, number, classify_submission
from fresh_plan import plan_checks
from four_block import audit_four_blocks

LIFECYCLE_FIELDS=("txHash","txHashSource","sender","nonce","transactionRole","submittedSlot",
 "submittedTimestamp","rpcAccepted","rpcError","firstObservedLayer","firstLayerTimestamp",
 "promotionCount","demotionCount","everPrioritized","finalLayer","dropReason","includedBlock",
 "includedSlot","receiptStatus","traceConfirmedBlock","traceConfirmedOutsideReceiptHorizon","traceEvidenceComplete")
LAYER_FIELDS=("relativeSlotIndex","snapshotUnixMillis","prioritizedNormalOld","prioritizedNormalFresh",
 "prioritizedAttack","readyNormalOld","readyNormalFresh","readyAttack","readyAttackTail",
 "sparseNormalOld","sparseNormalFresh","sparseAttack","readyUsedBytes",
 "readyCapacityBytes","sparseUsedBytes","sparseCapacityBytes",
 "normalDropCumulative","attackDropCumulative","freshPrioritizedEntries",
 "freshPromotionsToPrioritized","layerCountConsistent")
SLOT_FIELDS=("relativeSlotIndex","phase","group","oldNormalSubmitted","freshNormalSubmitted",
 "oldNormalAdmitted","freshNormalAdmitted","oldNormalRejected","freshNormalRejected","oldNormalUnknown","freshNormalUnknown",
 "oldNormalIncluded","freshNormalIncluded","attackIncluded","blockGasUsed",
 "blockTransactionCount")
RANK={"sparse":0,"ready":1,"prioritized":2}

def write_csv(path,fields,rows):
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore")
        w.writeheader();w.writerows(rows)

def read_csv(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))

def record_hash(r):
    value=r.get("hash") or r.get("localSignedHash")
    return value.lower() if value else None

def build_records(folder):
    outcomes=jsonl(folder/"transaction_outcomes.jsonl")
    probes=jsonl(folder/"fresh_probe.jsonl")
    records=outcomes+probes
    by_hash={}
    for r in records:
        h=record_hash(r)
        if not h:continue
        if h in by_hash:raise RuntimeError("Duplicate transaction hash in Fresh report")
        role=r.get("transactionRole")
        if not role:role="ATTACK_FIRST" if r["kind"]=="attack" and int(r["nonce"])==1 else ("ATTACK_TAIL" if r["kind"]=="attack" else "OLD_NORMAL")
        r["transactionRole"]=role
        by_hash[h]=r
    return records,by_hash

def trace_evidence(folder,by_hash):
    path=folder/"layertrace.jsonl"
    if not path.exists():raise RuntimeError("Native Besu layertrace missing")
    evidence=replay(path,by_hash)
    if not evidence["evidenceComplete"] or evidence["eventsAfterCheckpoint"]:
        raise RuntimeError("Native layer trace incomplete: "+str(evidence["issues"])+
                           f"; trailing events={evidence['eventsAfterCheckpoint']}")
    (folder/"fresh_trace_audit.json").write_text(json.dumps({
        k:evidence[k] for k in ("evidenceComplete","issues","checkpoint","eventsAfterCheckpoint","sourceSha256","counts")
    },indent=2)+"\n")
    watermark=int(evidence["checkpoint"]["written"])
    events=[]
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            e=json.loads(line)
            if e.get("event") in ("enter","leave","drop","reset") and int(e.get("seq",0))<=watermark:
                events.append(e)
    events.sort(key=lambda e:e["seq"])
    evidence.pop("history",None)
    return evidence,events

def per_slot_layers(config,anchor,events,by_hash,total,cutoff_origin_ms=None):
    seconds=config["secondsPerSlot"]; fs=config["freshSender"]
    if cutoff_origin_ms is None:
        cutoff_origin_ms=int(anchor.get("blockTimestamp",anchor["unixMillis"]//1000))*1000
    states={}; used={"ready":0,"sparse":0}; counts={"ready":0,"sparse":0,"prioritized":0}
    dropped=Counter(); result=[];pos=0
    for slot in range(total):
        cutoff=cutoff_origin_ms+(slot+1)*seconds*1000
        fresh_entries=fresh_promotions=0
        while pos<len(events) and int(events[pos].get("unixMillis",0))<cutoff:
            e=events[pos];pos+=1
            layer=str(e.get("layer","")).lower()
            h=str(e.get("hash","")).lower()
            role=by_hash.get(h,{}).get("transactionRole","")
            event=e["event"]
            if event=="enter" and layer=="prioritized" and role in ("FRESH_NORMAL","FRESH_PROBE"):
                fresh_entries+=1
                fresh_promotions+=str(e.get("reason","")).upper()=="PROMOTED"
            if event=="reset":
                states={key:value for key,value in states.items() if value!=layer}
                if layer in counts:counts[layer]=0
                if layer in used:used[layer]=0
                continue
            if event=="enter":states[h]=layer
            elif event in ("leave","drop"):states.pop(h,None)
            if event=="drop" and role:dropped["attack" if role.startswith("ATTACK") else "normal"]+=1
            if layer in counts and "layerCountAfter" in e:counts[layer]=int(e["layerCountAfter"])
            if layer in used and "layerBytesAfter" in e:used[layer]=int(e["layerBytesAfter"])
        row={k:0 for k in LAYER_FIELDS}
        row["relativeSlotIndex"]=slot
        row["snapshotUnixMillis"]=cutoff
        row["freshPrioritizedEntries"]=fresh_entries
        row["freshPromotionsToPrioritized"]=fresh_promotions
        row["readyUsedBytes"]=used["ready"];row["sparseUsedBytes"]=used["sparse"]
        row["readyCapacityBytes"]=fs["readyCapacityBytes"]
        row["sparseCapacityBytes"]=fs["sparseCapacityBytes"]
        row["normalDropCumulative"]=dropped["normal"]
        row["attackDropCumulative"]=dropped["attack"]
        for h,layer in states.items():
            role=by_hash.get(h,{}).get("transactionRole","")
            if role=="OLD_NORMAL":suffix="NormalOld"
            elif role in ("FRESH_NORMAL","FRESH_PROBE"):suffix="NormalFresh"
            elif role.startswith("ATTACK"):suffix="Attack"
            else:continue
            key=layer+suffix
            if key in row:row[key]+=1
            if layer=="ready" and role=="ATTACK_TAIL":row["readyAttackTail"]+=1
        row["layerCountConsistent"]=all(
            sum(row[layer+suffix] for suffix in ("NormalOld","NormalFresh","Attack"))==counts[layer]
            for layer in ("ready","sparse","prioritized"))
        result.append(row)
    return result

def trace_state_at(events, *, before_unix_millis=None, through_seq=None):
    counts={"prioritized":0,"ready":0,"sparse":0}
    used={"ready":0,"sparse":0}
    for event in events:
        if through_seq is not None and int(event["seq"])>through_seq:break
        if before_unix_millis is not None and int(event.get("unixMillis",0))>=before_unix_millis:continue
        layer=str(event.get("layer","")).lower()
        if layer not in counts:continue
        if event["event"]=="reset":
            counts[layer]=0
            if layer in used:used[layer]=0
            continue
        if "layerCountAfter" in event:counts[layer]=int(event["layerCountAfter"])
        if layer in used and "layerBytesAfter" in event:used[layer]=int(event["layerBytesAfter"])
    return dict(prioritizedCount=counts["prioritized"],readyCount=counts["ready"],
                sparseCount=counts["sparse"],readyUsedBytes=used["ready"],
                sparseUsedBytes=used["sparse"])

def probe_context(folder,records,events,config):
    probes=sorted((r for r in records if r.get("transactionRole")=="FRESH_PROBE"),
                  key=lambda r:int(r["attemptUnixMillis"]))
    if not probes:return []
    by_hash=defaultdict(list)
    for e in events:by_hash[str(e.get("hash","")).lower()].append(e)
    rows=[]
    for r in probes:
        attempt=int(r["attemptUnixMillis"])
        before=trace_state_at(events,before_unix_millis=attempt)
        matching=[e for e in by_hash.get(record_hash(r),[])
                  if int(e.get("unixMillis",0))>=attempt]
        first=matching[0] if matching else None
        after=trace_state_at(events,through_seq=int(first["seq"])) if first else None
        row=dict(txHash=record_hash(r),sender=r["sender"],nonce=r["nonce"],
            attemptedUnixMillis=attempt,rpcResult=classify_submission(r),
            firstTraceEvent=first["event"] if first else "Unknown",
            firstTraceSeq=first["seq"] if first else "Unknown",
            firstTraceUnixMillis=first.get("unixMillis","Unknown") if first else "Unknown",
            readyCapacityBytes=config["freshSender"]["readyCapacityBytes"],
            beforeReadyUsedBytes=before["readyUsedBytes"],
            beforePrioritizedCount=before["prioritizedCount"],
            afterFirstEventReadyUsedBytes=after["readyUsedBytes"] if after else "Unknown",
            afterFirstEventPrioritizedCount=after["prioritizedCount"] if after else "Unknown")
        rows.append(row)
    write_csv(folder/"fresh_probe_context.csv",tuple(rows[0]),rows)
    return rows

def analyze_group(root,group):
    root=Path(root);folder=root/group
    config=json.loads((root/"config.json").read_text())
    anchor=json.loads((folder/"anchor.json").read_text())
    schedule=jsonl(folder/"normal_schedule.jsonl")
    checks=plan_checks(schedule)
    saved=json.loads((folder/"fresh_plan_checks.json").read_text())
    if checks!=saved:raise RuntimeError("Fresh plan checks changed")
    base=jsonl(root/"normal_schedule.jsonl")
    base_check=plan_checks([dict(r,transactionRole="OLD_NORMAL") for r in base])
    if base_check["arrivalAndPriceSha256"]!=checks["arrivalAndPriceSha256"]:
        raise RuntimeError("Arrival/price plan changed")
    records,by_hash=build_records(folder)
    evidence,events=trace_evidence(folder,by_hash)
    choices=[]
    for e in evidence.get("capacityChoices",[]):
        choices.append(dict(seq=e.get("seq"),unixMillis=e.get("unixMillis"),
            layer=e.get("layer"),targetLayer=e.get("targetLayer"),
            actualHash=e.get("hash"),actualRole=by_hash.get(str(e.get("hash","")).lower(),{}).get("transactionRole","UNCLASSIFIED"),
            candidateHash=e.get("candidateHash"),
            candidateRole=by_hash.get(str(e.get("candidateHash","")).lower(),{}).get("transactionRole","UNCLASSIFIED"),
            requestedBytes=e.get("requestedBytes"),layerBytesBefore=e.get("layerBytesBefore"),
            candidateScore=e.get("candidateScore"),candidatePriority=e.get("candidatePriority")))
    write_csv(folder/"fresh_capacity_choices.csv",("seq","unixMillis","layer","targetLayer",
        "actualHash","actualRole","candidateHash","candidateRole","requestedBytes",
        "layerBytesBefore","candidateScore","candidatePriority"),choices)
    probes=probe_context(folder,records,events,config)
    slot_metrics=read_csv(folder/"per_block_metrics.csv")
    total=len(slot_metrics)
    layer_rows=per_slot_layers(config,anchor,events,by_hash,total)
    write_csv(folder/"fresh_sender_layer_state.csv",LAYER_FIELDS,layer_rows)
    event_map=defaultdict(list)
    for e in events:event_map[str(e.get("hash","")).lower()].append(e)
    block_to_slot={int(r["blockNumber"]):int(r["relativeSlotIndex"]) for r in slot_metrics if r["blockNumber"]}
    receipts={r["transactionHash"].lower():r for r in jsonl(folder/"block_receipts.jsonl")}
    receipt_horizon_block=max(block_to_slot,default=-1)
    life=[];included=defaultdict(Counter);sent=defaultdict(Counter)
    for r in records:
        h=record_hash(r)
        if not h:continue
        role=r["transactionRole"];slot=int(r.get("submittedSlot",(
            int(r.get("attemptUnixMillis",0))-anchor["unixMillis"])//(config["secondsPerSlot"]*1000)))
        classification=classify_submission(r)
        is_admitted=classification=="admitted"
        rpc_state=True if is_admitted else False if classification=="rejected" else "Unknown"
        if role!="ATTACK_FIRST" and role!="ATTACK_TAIL" and 0<=slot<total:
            sent[slot][(role,"submitted")]+=1
            sent[slot][(role,classification)]+=1
        receipt=r.get("receipt") or receipts.get(h)
        bn=number(receipt["blockNumber"]) if receipt else None
        inslot=block_to_slot.get(bn) if bn is not None else None
        if inslot is not None:included[inslot][role]+=1
        txevents=event_map[h]
        confirmations=[e for e in txevents if e["event"]=="leave" and
            str(e.get("scope","")).upper()=="POOL" and str(e.get("reason","")).upper()=="CONFIRMED"]
        trace_confirmed_block=int(confirmations[-1]["poolBlockNumber"]) if confirmations and confirmations[-1].get("poolBlockNumber") is not None else None
        enters=[e for e in txevents if e["event"]=="enter"]
        prev=None;promotions=demotions=0
        for e in txevents:
            if e["event"]=="enter":
                current=str(e.get("layer","")).lower()
                if prev in RANK and current in RANK:
                    promotions+=RANK[current]>RANK[prev]
                    demotions+=RANK[current]<RANK[prev]
                prev=current
        life.append(dict(txHash=h,txHashSource="RPC" if r.get("hash") else "LOCAL_SIGNED",
            sender=r["sender"],nonce=r["nonce"],transactionRole=role,
            submittedSlot=slot,submittedTimestamp=r.get("attemptUnixMillis",""),
            rpcAccepted=rpc_state,rpcError=r.get("error") or "",
            firstObservedLayer=enters[0].get("layer","Unknown") if enters else "Unknown",
            firstLayerTimestamp=enters[0].get("unixMillis","") if enters else "",
            promotionCount=promotions,demotionCount=demotions,
            everPrioritized=any(e["event"]=="enter" and str(e.get("layer","")).lower()=="prioritized" for e in txevents),
            finalLayer="INCLUDED" if receipt else "Unknown",dropReason="",
            includedBlock=bn if bn is not None else "",
            includedSlot=inslot if inslot is not None else "",
            receiptStatus=receipt.get("status","") if receipt else "",
            traceConfirmedBlock=trace_confirmed_block if trace_confirmed_block is not None else "",
            traceConfirmedOutsideReceiptHorizon=bool(not receipt and trace_confirmed_block is not None and trace_confirmed_block>receipt_horizon_block),
            traceEvidenceComplete=True))
    state_by_hash={s["hash"]:s for s in evidence["states"]}
    for r in life:
        if r["finalLayer"]=="INCLUDED":continue
        state=state_by_hash.get(r["txHash"],{})
        if state.get("observedState")=="IN_LAYER":r["finalLayer"]=state.get("layer","Unknown")
        elif state.get("observedState")=="POOL_DROPPED":
            r["finalLayer"]="DROPPED";r["dropReason"]=state.get("lastReason","")
        elif state.get("observedState","").startswith("REMOVED_"):
            r["finalLayer"]=state["observedState"]
        elif r["rpcAccepted"] is False:r["finalLayer"]="RPC_REJECTED"
        elif r["rpcAccepted"]=="Unknown":r["finalLayer"]="RPC_UNKNOWN"
    write_csv(folder/"fresh_sender_tx_lifecycle.csv",LIFECYCLE_FIELDS,life)
    slot_rows=[]
    for i,m in enumerate(slot_metrics):
        row=dict(relativeSlotIndex=i,phase=m["phase"],group=group,
                 attackIncluded=m["attackIncluded"],blockGasUsed=m["blockGasUsed"],
                 blockTransactionCount=m["totalIncludedTransactions"])
        for role,prefix in (("OLD_NORMAL","oldNormal"),("FRESH_NORMAL","freshNormal")):
            row[prefix+"Submitted"]=sent[i][(role,"submitted")]
            row[prefix+"Admitted"]=sent[i][(role,"admitted")]
            row[prefix+"Rejected"]=sent[i][(role,"rejected")]
            row[prefix+"Unknown"]=sent[i][(role,"unknown")]
            row[prefix+"Included"]=included[i][role]
        slot_rows.append(row)
    write_csv(folder/"fresh_sender_per_slot.csv",SLOT_FIELDS,slot_rows)
    if sum(int(r["oldNormalIncluded"])+int(r["freshNormalIncluded"]) for r in slot_rows)!=int(
       json.loads((folder/"phase2_summary.json").read_text())["normalIncluded"]):
        raise RuntimeError("Fresh/old receipt count does not match Phase 2 summary")
    switch=json.loads((folder/"fresh_switch_state.json").read_text())
    switch_slot=switch["plannedSlot"]
    planned_cutoff = int(switch.get("plannedUnixMillis",
        anchor["unixMillis"] + switch_slot * config["secondsPerSlot"] * 1000))
    snapshot_cutoff = (int(switch["observedUnixMillis"]) if config.get("evaluationV2")
                       else planned_cutoff)
    switch["layerBeforeSwitch"]=per_slot_layers(config,anchor,events,by_hash,switch_slot,
        cutoff_origin_ms=snapshot_cutoff-switch_slot*config["secondsPerSlot"]*1000)[switch_slot-1]
    switch["layerStateSource"]=f"reconstructed from native LayerTrace before {snapshot_cutoff} Unix ms"
    first_fresh_attempt=min((int(r["attemptUnixMillis"]) for r in records if r.get("transactionRole") in ("FRESH_NORMAL","FRESH_PROBE")),default=None)
    switch["firstFreshAttemptUnixMillis"]=first_fresh_attempt
    switch["liveSnapshotPrecedesFresh"]=switch["observedUnixMillis"]<=first_fresh_attempt if first_fresh_attempt is not None else None
    switch["snapshotLeadMillis"]=(first_fresh_attempt-int(switch["observedUnixMillis"])
                                  if first_fresh_attempt is not None else None)
    detail = config["freshGroups"][group]
    attack_group = detail["mode"] == "attack"
    expected_at_switch = (125 if detail.get("attackProfile") == "single" else
                          config["attackSenders"])
    switch["expectedAttackFirstIncluded"] = (
        switch["attackFirstIncluded"] == expected_at_switch
        if attack_group and not config.get("evaluationV2") else None)
    switch["expected125AttackFirstIncluded"] = (
        switch["expectedAttackFirstIncluded"] if attack_group and not config.get("attackWaves") else None)
    (folder/"fresh_switch_state.json").write_text(json.dumps(switch,indent=2)+"\n")
    from fresh_tables import nonce_balance
    nonce_balance(folder,config)
    result=dict(group=group,planChecks=checks,traceComplete=True,
        layerMismatchSlots=[int(r["relativeSlotIndex"]) for r in layer_rows if not r["layerCountConsistent"]],
        probeCount=len(probes),
        traceConfirmedOutsideReceiptHorizon=sum(r["traceConfirmedOutsideReceiptHorizon"] for r in life),
        freshNonce0=[r for r in life if r["transactionRole"] in ("FRESH_NORMAL","FRESH_PROBE") and int(r["nonce"])==0],
        switchState=switch,normalIncluded=int(json.loads((folder/"phase2_summary.json").read_text())["normalIncluded"]))
    if config.get("attackWaves") and attack_group and detail.get("attackProfile") != "single":
        result["fourBlockAudit"]=audit_four_blocks(config,folder,slot_metrics)
    result["freshNonce0Summary"]=dict(submitted=len(result["freshNonce0"]),
        admitted=sum(r["rpcAccepted"] is True for r in result["freshNonce0"]),
        rpcUnknown=sum(r["rpcAccepted"]=="Unknown" for r in result["freshNonce0"]),
        reachedPrioritized=sum(any(e["event"]=="enter" and e.get("layer")=="prioritized"
                 for e in event_map[r["txHash"]]) for r in result["freshNonce0"]),
        included=sum(r["includedBlock"]!="" for r in result["freshNonce0"]))
    result.pop("freshNonce0")
    (folder/"fresh_sender_summary.json").write_text(json.dumps(result,indent=2)+"\n")
    return result

def compare_groups(root):
    root=Path(root); groups={}
    config=json.loads((root/"config.json").read_text())
    for g in config["freshGroups"]:
        p=root/g/"fresh_sender_summary.json"
        if p.exists():groups[g]=json.loads(p.read_text())
    sha={r["planChecks"]["arrivalAndPriceSha256"] for r in groups.values()}
    if len(sha)>1:raise RuntimeError("Group arrival plans differ")
    from fresh_tables import tables
    result=dict(groups=groups,arrivalAndPriceSha256=next(iter(sha),None),tables=tables(root))
    if config.get("postAttackRecovery"):
        from postattack_report import summarize_postattack
        result["postAttackRecovery"]=summarize_postattack(root,groups)
    elif config.get("strengthPilot"):
        from strength_pilot_report import summarize_pilot
        result["strengthPilot"]=summarize_pilot(root,groups)
    elif config.get("evaluationV2"):
        from v2_report import summarize_v2
        result["evaluationV2"]=summarize_v2(root,groups)
    (root/"fresh_comparison.json").write_text(json.dumps(result,indent=2)+"\n")
    return result
