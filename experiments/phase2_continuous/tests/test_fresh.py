"""Small offline Fresh Sender smoke fixtures. No Kurtosis network is started."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from fresh_run import config_checked,base_plan
from fresh_plan import plan_for_group,plan_checks,write_group_plan
from fresh_report import analyze_group, probe_context
from metrics import setup_fee_totals

def jl(path,records):
    path.write_text("".join(json.dumps(r)+"\n" for r in records))

class FreshTests(unittest.TestCase):
    def test_matched_plan_and_funding_count(self):
        c=config_checked(HERE/"config_fresh_besu.json")
        old,fresh,base=base_plan(c,"seed01")
        b=plan_for_group(base,old,fresh,"original",12)
        f=plan_for_group(base,old,fresh,"fresh-after-switch",12)
        self.assertEqual(len(base),8189)
        self.assertEqual(len(set(a["address"].lower() for a in old+fresh)),110)
        self.assertEqual(plan_checks(b)["arrivalAndPriceSha256"],plan_checks(f)["arrivalAndPriceSha256"])
        self.assertNotEqual(plan_checks(b)["senderNonceSha256"],plan_checks(f)["senderNonceSha256"])
        self.assertEqual(sum(r["transactionRole"]=="FRESH_NORMAL" for r in f),6239)
        before=[r for r in f if r["slotIndex"]<12]
        self.assertEqual(len(before),1950)
        self.assertEqual([r for r in f if r["transactionRole"]=="FRESH_NORMAL"][0]["nonce"],0)
        self.assertEqual([r["offsetMillis"] for r in f],[r["offsetMillis"] for r in b])
        self.assertEqual([r["gasPriceWei"] for r in f],[r["gasPriceWei"] for r in b])
        self.assertEqual(c["attackFirstPaddingBytes"],0)
        self.assertEqual(c["attackTailPaddingBytes"],8192)
        self.assertEqual(c["secondsPerSlot"],300)
    def test_offline_lifecycle_smoke(self):
        config=config_checked(HERE/"config_fresh_besu.json")
        config["secondsPerSlot"]=1
        config["freshSender"]["switchSlot"]=1
        h="0x"+"a"*64
        old="0x"+"1"*40;fresh="0x"+"2"*40
        base=[dict(index=0,offsetMillis=100,slotIndex=0,senderIndex=0,
                   sender=old,label="n00000-n1",nonce=0,gasPriceWei=5),
              dict(index=1,offsetMillis=1100,slotIndex=1,senderIndex=0,
                   sender=old,label="n00000-n2",nonce=1,gasPriceWei=5)]
        planned=plan_for_group(base,[dict(address=old,label="n00000")],
                               [dict(address=fresh,label="f00000")],"fresh-after-switch",1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);group="F1";d=root/group;d.mkdir()
            (root/"config.json").write_text(json.dumps(config))
            jl(root/"normal_schedule.jsonl",base)
            write_group_plan(root,group,planned)
            jl(d/"transaction_outcomes.jsonl",[dict(kind="normal",transactionRole="FRESH_NORMAL",
                hash=h,sender=fresh,label="f00000-n1",nonce=0,submittedSlot=1,attemptUnixMillis=1100,
                error=None,errorKind=None,receipt=dict(transactionHash=h,blockNumber="0x2",status="0x1"))])
            jl(d/"block_receipts.jsonl",[dict(transactionHash=h,blockNumber="0x2",status="0x1")])
            jl(d/"blocks.jsonl",[dict(number="0x1",baseFeePerGas="0x1"),dict(number="0x2",baseFeePerGas="0x1")])
            (d/"anchor.json").write_text(json.dumps(dict(unixMillis=0)))
            (d/"fresh_switch_state.json").write_text(json.dumps(dict(plannedSlot=1,
                observedUnixMillis=1000,observedBlock=1,attackFirstIncluded=0,
                attackBroadcastComplete=True)))
            (d/"setup_accounts.json").write_text(json.dumps([dict(label="f00000",address=fresh,
                nonce=0,balanceWei=str(50*10**18),code="0x")]))
            (d/"fresh_accounts_final.json").write_text(json.dumps([dict(label="f00000",address=fresh,
                nonce=1,balanceWei=str(49*10**18),code="0x")]))
            (d/"phase2_summary.json").write_text(json.dumps(dict(normalIncluded=1)))
            with (d/"per_block_metrics.csv").open("w",newline="") as file:
                w=csv.DictWriter(file,fieldnames=("relativeSlotIndex","phase","blockNumber",
                    "attackIncluded","blockGasUsed","totalIncludedTransactions"))
                w.writeheader();w.writerows([
                    dict(relativeSlotIndex=0,phase="pre_attack",blockNumber=1,
                         attackIncluded=0,blockGasUsed=0,totalIncludedTransactions=0),
                    dict(relativeSlotIndex=1,phase="attack_observation",blockNumber=2,
                         attackIncluded=0,blockGasUsed=21000,totalIncludedTransactions=1)])
            jl(d/"layertrace.jsonl",[
                dict(schema=1,event="session_start",session="smoke"),
                dict(schema=1,event="enter",session="smoke",seq=1,unixMillis=1200,
                     hash=h,sender=fresh,nonce="0",layer="ready",reason="NEW",
                     scope="LAYER",layerBytesAfter=100,layerCountAfter=1),
                dict(schema=1,event="leave",session="smoke",seq=2,unixMillis=1250,
                     hash=h,sender=fresh,nonce="0",layer="ready",reason="PROMOTED",
                     scope="LAYER",layerBytesAfter=0,layerCountAfter=0),
                dict(schema=1,event="enter",session="smoke",seq=3,unixMillis=1251,
                     hash=h,sender=fresh,nonce="0",layer="prioritized",reason="PROMOTED",
                     scope="LAYER",layerBytesAfter=100,layerCountAfter=1),
                dict(schema=1,event="leave",session="smoke",seq=4,unixMillis=1400,
                     hash=h,sender=fresh,nonce="0",layer="prioritized",reason="CONFIRMED",
                     scope="POOL",layerBytesAfter=0,layerCountAfter=0),
                dict(schema=1,event="checkpoint",session="smoke",written=4,assigned=4,dropped=0)])
            result=analyze_group(root,group)
            self.assertTrue(result["traceComplete"])
            with (d/"fresh_sender_tx_lifecycle.csv").open(newline="") as file:
                life=list(csv.DictReader(file))
            self.assertEqual(len(life),1)
            self.assertEqual(life[0]["firstObservedLayer"],"ready")
            self.assertEqual(life[0]["promotionCount"],"1")
            self.assertEqual(life[0]["everPrioritized"],"True")
            self.assertEqual(life[0]["includedSlot"],"1")
            with (d/"fresh_sender_per_slot.csv").open(newline="") as file:
                slots=list(csv.DictReader(file))
            self.assertEqual(slots[1]["freshNormalIncluded"],"1")
            self.assertEqual(result["freshNonce0Summary"]["included"],1)
            self.assertEqual(result["freshNonce0Summary"]["reachedPrioritized"],1)
            with (d/"fresh_sender_layer_state.csv").open(newline="") as file:
                layers=list(csv.DictReader(file))
            self.assertEqual(layers[1]["freshPrioritizedEntries"],"1")
            self.assertEqual(layers[1]["freshPromotionsToPrioritized"],"1")
            subprocess.run([sys.executable,str(HERE/"fresh_plot.py"),"--run",str(root)],check=True)
            figures=root/"fresh_figures"
            for name in ("figure1_fresh_inclusion","figure2_admission_layer","figure3_ready_promotion"):
                self.assertTrue((figures/(name+".png")).is_file())
                self.assertTrue((figures/(name+".pdf")).is_file())
            self.assertTrue((figures/"source_manifest.json").is_file())
    def test_probe_context_uses_native_first_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            h="0x"+"c"*64
            events=[dict(event="enter",seq=1,unixMillis=900,hash="0x"+"a"*64,
                         layer="ready",layerBytesAfter=100,layerCountAfter=1),
                    dict(event="enter",seq=2,unixMillis=1100,hash=h,
                         layer="prioritized",layerBytesAfter=200,layerCountAfter=1)]
            records=[dict(kind="normal",transactionRole="FRESH_PROBE",hash=h,
                          sender="0x"+"2"*40,nonce=0,attemptUnixMillis=1000,
                          errorKind=None,error=None)]
            rows=probe_context(folder,records,events,
                dict(freshSender=dict(readyCapacityBytes=50000000)))
            self.assertEqual(rows[0]["beforeReadyUsedBytes"],100)
            self.assertEqual(rows[0]["beforePrioritizedCount"],0)
            self.assertEqual(rows[0]["afterFirstEventPrioritizedCount"],1)
            self.assertTrue((folder/"fresh_probe_context.csv").exists())

if __name__=="__main__":unittest.main()
