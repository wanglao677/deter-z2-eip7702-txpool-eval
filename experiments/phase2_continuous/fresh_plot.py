"""Plot only observed Fresh Sender data; no interpolation or synthetic values."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def rows(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))
def series(data,key):
    return [int(r[key]) for r in data]
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--out",type=Path)
    a=p.parse_args();root=a.run.resolve();out=(a.out or root/"fresh_figures").resolve()
    out.mkdir(parents=True,exist_ok=True)
    paths=[];data={}
    for g in ("B1","F0","F1","P1"):
        f=root/g/"fresh_sender_per_slot.csv"
        if f.exists():data[g]=rows(f);paths.append(f)
    if not data:raise RuntimeError("No real Fresh Sender per-slot data")
    if any(name in data for name in ("B1","F0","F1")):
        fig,ax=plt.subplots(figsize=(11,4))
        for name,color in (("B1","#b54545"),("F0","#399a5a"),("F1","#3355ad")):
            if name not in data:continue
            d=data[name];x=series(d,"relativeSlotIndex")
            if name=="F1":
                ax.plot(x,series(d,"oldNormalIncluded"),label="F1 old",color="#9ba7d2")
                ax.plot(x,series(d,"freshNormalIncluded"),label="F1 fresh",color=color)
            else:
                ax.plot(x,[int(r["oldNormalIncluded"])+int(r["freshNormalIncluded"]) for r in d],
                        label=name,color=color)
        ax.axvline(12,color="black",linestyle="--",alpha=.5)
        ax.set(xlabel="Relative slot",ylabel="Normal included",title="Figure 1: Fresh sender normal inclusion")
        ax.legend();fig.tight_layout();fig.savefig(out/"figure1_fresh_inclusion.png",dpi=180);fig.savefig(out/"figure1_fresh_inclusion.pdf");plt.close(fig)
    g="F1" if "F1" in data else "P1" if "P1" in data else None
    if g:
        d=data[g];x=series(d,"relativeSlotIndex")
        life_file=root/g/"fresh_sender_tx_lifecycle.csv";paths.append(life_file)
        life=rows(life_file);first=Counter((int(r["submittedSlot"]),r["firstObservedLayer"].lower())
            for r in life if r["transactionRole"] in ("FRESH_NORMAL","FRESH_PROBE"))
        fig,ax=plt.subplots(figsize=(11,4))
        admitted=(series(d,"freshNormalAdmitted") if g=="F1" else
                  [sum(int(r["submittedSlot"])==i and r["rpcAccepted"]=="True" and r["transactionRole"]=="FRESH_PROBE" for r in life) for i in x])
        ax.plot(x,admitted,label="RPC admitted")
        for layer in ("prioritized","ready","sparse","unknown"):
            ax.plot(x,[first[(i,layer)] for i in x],label="First layer: "+layer)
        ax.set(xlabel="Relative slot",ylabel="Fresh transactions",title="Figure 2: Admission and first observed layer")
        ax.legend(ncol=3);fig.tight_layout();fig.savefig(out/"figure2_admission_layer.png",dpi=180);fig.savefig(out/"figure2_admission_layer.pdf");plt.close(fig)
        layers_file=root/g/"fresh_sender_layer_state.csv";paths.append(layers_file)
        layers=rows(layers_file)
        fig,ax=plt.subplots(figsize=(11,4))
        ax.plot(x,series(layers,"readyAttackTail"),label="Attack tails in Ready",color="#c75050")
        ax.plot(x,series(layers,"freshPrioritizedEntries"),label="Fresh entries into Prioritized",color="#3d73af")
        fresh_included=(series(d,"freshNormalIncluded") if g=="F1" else
                        [sum(r["transactionRole"]=="FRESH_PROBE" and r["includedSlot"]==str(i) for r in life) for i in x])
        ax.plot(x,fresh_included,label="Fresh included",color="#41a66f")
        ax2=ax.twinx()
        ax2.plot(x,[100*int(r["readyUsedBytes"])/int(r["readyCapacityBytes"]) for r in layers],
                 label="Ready occupancy %",color="#a07020",linestyle="--")
        ax.set(xlabel="Relative slot",ylabel="Transaction count",title="Figure 3: Ready occupancy and Fresh progress")
        ax2.set_ylabel("Ready capacity used (%)")
        ax.legend(loc="upper left");ax2.legend(loc="upper right");fig.tight_layout()
        fig.savefig(out/"figure3_ready_promotion.png",dpi=180);fig.savefig(out/"figure3_ready_promotion.pdf");plt.close(fig)
    manifest={str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in paths}
    (out/"source_manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(out)
if __name__=="__main__":main()
