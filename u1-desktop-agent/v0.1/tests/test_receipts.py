import json
from pathlib import Path
from u1_desktop_agent.receipts import ReceiptLog

def test_receipts_chain_and_redact_text(tmp_path: Path):
    log=ReceiptLog(tmp_path/"receipts.jsonl")
    first=log.append({"kind":"type_text","text":"private message"},"executed","ok")
    second=log.append({"kind":"press_key","key":"tab"},"executed","ok")
    assert first["previous_hash"]=="0"*64
    assert second["previous_hash"]==first["hash"]
    stored=json.loads((tmp_path/"receipts.jsonl").read_text().splitlines()[0])
    assert "private message" not in json.dumps(stored)
    assert stored["action"]["character_count"]==14
