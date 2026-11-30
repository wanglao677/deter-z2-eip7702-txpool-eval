"""Read-only Fresh Sender comparison tables and nonce/balance checks."""
import csv
import json
from pathlib import Path
from collections import Counter
from metrics import jsonl, number

def read(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))
def save(path,rows):
    if not rows:return
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore");w.writeheader();w.writerows(rows)

def nonce_balance(folder,config):
    setup={r["label"]:r for r in json.loads((folder/"setup_accounts.json").read_text())}
    final={r["label"]:r for r in json.loads((folder/"fresh_accounts_final.json").read_text())}
    life=read(folder/"fresh_sender_tx_lifecycle.csv")
    switch=json.loads((folder/"fresh_switch_state.json").read_text())
    blocks=jsonl(folder/"blocks.jsonl")
    block=next((b for b in blocks if number(b["number"])==switch["observedBlock"]),None)
    basefee=number(block["baseFeePerGas"]) if block else None
    by_sender={}
    for r in life:
        if r["transactionRole"] in ("FRESH_NORMAL","FRESH_PROBE"):
            by_sender.setdefault(r["sender"].lower(),[]).append(r)
    rows=[]
    for label,s in setup.items():
        if not label.startswith("f"):continue
        rs=by_sender.get(s["address"].lower(),[])
        accepted=sorted(int(r["nonce"]) for r in rs if r["rpcAccepted"]=="True")
        signed_fee=config["priceUnitWei"]*config["normalPriceMultiplier"]
        rows.append(dict(label=label,sender=s["address"],setupNonce=s["nonce"],
            setupBalanceWei=s["balanceWei"],setupCode=s["code"],
            finalNonce=final.get(label,{}).get("nonce","Unknown"),
            finalBalanceWei=final.get(label,{}).get("balanceWei","Unknown"),
            lowestAcceptedNonce=min(accepted) if accepted else "",
            missingBetweenAccepted=sum(n not in accepted for n in range(min(accepted),max(accepted)+1)) if accepted else "",
            missingBeforeLowestAccepted=max(0,min(accepted)-number(final[label]["nonce"])) if accepted and label in final else "Unknown",
            nonceZeroAdmitted=any(int(r["nonce"])==0 and r["rpcAccepted"]=="True" for r in rs),
            nonceZeroIncluded=any(int(r["nonce"])==0 and r["includedBlock"]!="" for r in rs),
            signedGasPriceWei=signed_fee,baseFeeAtSwitchWei=basefee if basefee is not None else "Unknown",
            gasPriceMeetsBaseFee=(signed_fee>=basefee) if basefee is not None else "Unknown",
            setupCanAffordFirstMaxFee=int(s["balanceWei"])>=config["normalGas"]*signed_fee+1,
            finalCanAffordFirstMaxFee=(int(final[label]["balanceWei"])>=config["normalGas"]*signed_fee+1) if label in final else "Unknown"))
    save(folder/"fresh_nonce_balance.csv",rows)
    return rows

def tables(root):
    root=Path(root); rows={};layers={};life={}
    config=json.loads((root/"config.json").read_text())
    details=config["freshGroups"]
    attacked=[g for g,v in details.items() if v["mode"]=="attack" and v["senderPolicy"]!="probe-only"]
    fresh=[g for g,v in details.items() if v["senderPolicy"]=="fresh-after-switch"]
    for g in details:
        d=root/g
        if (d/"fresh_sender_per_slot.csv").exists():
            rows[g]=read(d/"fresh_sender_per_slot.csv")
            layers[g]=read(d/"fresh_sender_layer_state.csv")
            life[g]=read(d/"fresh_sender_tx_lifecycle.csv")
    A=[]
    for g in attacked:
        if g not in rows:continue
        switch_slot=int(json.loads((root/g/"fresh_switch_state.json").read_text())["plannedSlot"])
        during=[r for r in rows[g] if int(r["relativeSlotIndex"])>=switch_slot]
        normal=[r for r in life[g] if r["transactionRole"] in ("OLD_NORMAL","FRESH_NORMAL") and int(r["submittedSlot"])>=switch_slot]
        streak=best=0;first=""
        for r in during:
            n=int(r["oldNormalIncluded"])+int(r["freshNormalIncluded"])
            streak=streak+1 if n==0 else 0;best=max(best,streak)
            if n and first=="":first=r["relativeSlotIndex"]
        A.append(dict(group=g,normalSubmitted=sum(int(r["oldNormalSubmitted"])+int(r["freshNormalSubmitted"]) for r in during),
            rpcAdmitted=sum(int(r["oldNormalAdmitted"])+int(r["freshNormalAdmitted"]) for r in during),
            normalIncluded=sum(int(r["oldNormalIncluded"])+int(r["freshNormalIncluded"]) for r in during),
            finalDropped=sum(r["finalLayer"]=="DROPPED" for r in normal),
            finalInPool=sum(r["finalLayer"] in ("prioritized","ready","sparse") for r in normal),
            longestZeroInclusionSlots=best,firstRecoverySlot=first if first!="" else "NOT_OBSERVED"))
    B=[]
    for g in fresh:
        if g not in life:continue
        zero=[r for r in life[g] if r["transactionRole"]=="FRESH_NORMAL" and int(r["nonce"])==0]
        B.append(dict(group=g,nonceZeroSubmitted=len(zero),nonceZeroAdmitted=sum(r["rpcAccepted"]=="True" for r in zero),
            nonceZeroEnteredPrioritized=sum(r["everPrioritized"]=="True" for r in zero),
            nonceZeroIncluded=sum(r["includedBlock"]!="" for r in zero),
            nonceZeroNotIncluded=sum(r["includedBlock"]=="" for r in zero)))
    C=[]
    for g in attacked:
        if g not in layers:continue
        switch=json.loads((root/g/"fresh_switch_state.json").read_text())
        at=switch["layerBeforeSwitch"]
        last=layers[g][-1]
        C.append(dict(group=g,readyAttackTailAtSwitch=at["readyAttackTail"],
            readyOccupancyAtSwitch=float(at["readyUsedBytes"])/float(at["readyCapacityBytes"]),
            sparseNormalAtEnd=int(last["sparseNormalOld"])+int(last["sparseNormalFresh"]),
            freshNormalPromoted=sum(int(r["freshPromotionsToPrioritized"]) for r in layers[g]),
            freshNormalEnteredPrioritized=sum(int(r["freshPrioritizedEntries"]) for r in layers[g]),
            freshNormalDropped=sum(r["transactionRole"]=="FRESH_NORMAL" and r["finalLayer"]=="DROPPED" for r in life[g])))
    for name,data in (("fresh_table_A_service.csv",A),("fresh_table_B_nonce0.csv",B),("fresh_table_C_pool.csv",C)):
        save(root/name,data)
    return dict(tableA=A,tableB=B,tableC=C)
