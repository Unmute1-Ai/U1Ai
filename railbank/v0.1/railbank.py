"""U1 RailBank Core v0.1.0 - auditable internal ledger primitives.
This package records signed instructions and internal book entries. It does NOT
connect to banks, transmit money, custody funds, or prove an obligation exists.
"""
from __future__ import annotations
import base64, hashlib, json, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization

SCHEMA_VERSION = 1
DOMAIN = b"U1-RAILBANK-INSTRUCTION-v1\\x00"

class RailBankError(Exception): pass
class AuthorizationError(RailBankError): pass
class IntegrityError(RailBankError): pass
class InsufficientFunds(RailBankError): pass
class StateError(RailBankError): pass

def canonical_bytes(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def new_keypair() -> tuple[str, str]:
    private = Ed25519PrivateKey.generate()
    pub = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    prv = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return base64.b64encode(prv).decode(), base64.b64encode(pub).decode()

def sign_payload(private_b64: str, payload: dict[str, Any]) -> str:
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_b64))
    return base64.b64encode(key.sign(DOMAIN + canonical_bytes(payload))).decode()

def verify_payload(public_b64: str, payload: dict[str, Any], signature_b64: str) -> None:
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(
            base64.b64decode(signature_b64), DOMAIN + canonical_bytes(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise IntegrityError("Instruction signature invalid") from exc

class RailBank:
    def __init__(self, db_path: str | Path = "railbank.sqlite3"):
        self.db_path = str(db_path)
        self.db = sqlite3.connect(self.db_path, isolation_level="IMMEDIATE")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self._schema()

    def close(self): self.db.close()

    def _schema(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(
          account_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, denomination TEXT NOT NULL,
          account_kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS keys(
          key_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, role TEXT NOT NULL,
          public_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'ACTIVE', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS instructions(
          instruction_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
          obligor_id TEXT NOT NULL, payer_id TEXT NOT NULL, debit_account TEXT NOT NULL,
          payee_id TEXT NOT NULL, credit_account TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
          denomination TEXT NOT NULL, nonce INTEGER NOT NULL CHECK(nonce>0), issued_at TEXT NOT NULL,
          expires_at TEXT NOT NULL, payload_json TEXT NOT NULL, payer_key_id TEXT NOT NULL,
          payer_signature TEXT NOT NULL, status TEXT NOT NULL, accepted_at TEXT, accepted_by_key_id TEXT,
          acceptance_signature TEXT, settled_at TEXT, FOREIGN KEY(debit_account) REFERENCES accounts(account_id),
          FOREIGN KEY(credit_account) REFERENCES accounts(account_id), FOREIGN KEY(payer_key_id) REFERENCES keys(key_id));
        CREATE TABLE IF NOT EXISTS nonces(owner_id TEXT NOT NULL, nonce INTEGER NOT NULL, instruction_id TEXT NOT NULL UNIQUE,
          PRIMARY KEY(owner_id, nonce));
        CREATE TABLE IF NOT EXISTS journal(
          sequence INTEGER PRIMARY KEY AUTOINCREMENT, entry_id TEXT NOT NULL UNIQUE, instruction_id TEXT NOT NULL,
          account_id TEXT NOT NULL, direction TEXT NOT NULL CHECK(direction IN ('DEBIT','CREDIT')),
          amount_minor INTEGER NOT NULL CHECK(amount_minor>0), denomination TEXT NOT NULL,
          previous_hash TEXT NOT NULL, entry_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
          FOREIGN KEY(instruction_id) REFERENCES instructions(instruction_id), FOREIGN KEY(account_id) REFERENCES accounts(account_id));
        CREATE TABLE IF NOT EXISTS external_evidence(
          evidence_id TEXT PRIMARY KEY, instruction_id TEXT NOT NULL, evidence_type TEXT NOT NULL,
          reference TEXT NOT NULL, verified_by TEXT NOT NULL, verified_at TEXT NOT NULL,
          evidence_hash TEXT NOT NULL, FOREIGN KEY(instruction_id) REFERENCES instructions(instruction_id));
        CREATE TRIGGER IF NOT EXISTS journal_no_update BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        PRAGMA user_version=1;
        """)

    def create_account(self, account_id: str, owner_id: str, denomination: str, account_kind: str="CUSTOMER"):
        if not all([account_id, owner_id, denomination]): raise ValueError("account fields required")
        self.db.execute("INSERT INTO accounts VALUES(?,?,?,?,?,?)", (account_id, owner_id, denomination, account_kind, "OPEN", utc_now()))

    def register_key(self, key_id: str, owner_id: str, role: str, public_key_b64: str):
        if role not in {"PAYER", "PAYEE_ACCEPTOR", "OPERATOR", "AUDITOR"}: raise ValueError("unsupported key role")
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        self.db.execute("INSERT INTO keys VALUES(?,?,?,?,?,?)", (key_id, owner_id, role, public_key_b64, "ACTIVE", utc_now()))

    def revoke_key(self, key_id: str):
        cur=self.db.execute("UPDATE keys SET status='REVOKED' WHERE key_id=? AND status='ACTIVE'",(key_id,))
        if cur.rowcount != 1: raise AuthorizationError("Key not active or unknown")

    def _key(self, key_id: str, owner_id: str, role: str):
        row=self.db.execute("SELECT * FROM keys WHERE key_id=?",(key_id,)).fetchone()
        if not row or row['status']!='ACTIVE' or row['owner_id']!=owner_id or row['role']!=role:
            raise AuthorizationError("Key is not active or lacks required owner/role authority")
        return row

    def make_instruction(self, *, idempotency_key: str, obligor_id: str, payer_id: str,
                         debit_account: str, payee_id: str, credit_account: str,
                         amount_minor: int, denomination: str, nonce: int,
                         expires_at: str, payer_key_id: str, payer_private_key_b64: str) -> dict[str, Any]:
        if amount_minor <= 0 or nonce <= 0: raise ValueError("amount and nonce must be positive integers")
        debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(debit_account,)).fetchone()
        credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(credit_account,)).fetchone()
        if not debit or not credit: raise ValueError("both accounts must exist")
        if debit['owner_id'] != payer_id or credit['owner_id'] != payee_id: raise AuthorizationError("Account owner does not match payer/payee")
        if debit['denomination'] != denomination or credit['denomination'] != denomination: raise ValueError("denomination mismatch; no implicit conversion")
        if debit['status']!='OPEN' or credit['status']!='OPEN': raise StateError("account is not open")
        key=self._key(payer_key_id,payer_id,"PAYER")
        payload={"version":"u1r/1","instruction_id":"urn:uuid:"+str(uuid.uuid4()),
          "idempotency_key":idempotency_key,"obligor_id":obligor_id,"payer_id":payer_id,
          "debit_account":debit_account,"payee_id":payee_id,"credit_account":credit_account,
          "amount_minor":amount_minor,"denomination":denomination,"nonce":nonce,
          "issued_at":utc_now(),"expires_at":expires_at,"payer_key_id":payer_key_id}
        signature=sign_payload(payer_private_key_b64,payload)
        verify_payload(key['public_key'],payload,signature)
        return {"payload":payload,"payer_signature":signature}

    def submit_instruction(self, signed: dict[str, Any]):
        p=signed['payload']; sig=signed['payer_signature']
        required={"version","instruction_id","idempotency_key","obligor_id","payer_id","debit_account","payee_id","credit_account","amount_minor","denomination","nonce","issued_at","expires_at","payer_key_id"}
        if set(p)!=required or p['version']!="u1r/1": raise IntegrityError("Unexpected or incomplete signed payload")
        if datetime.fromisoformat(p['expires_at'].replace('Z','+00:00')) <= datetime.now(timezone.utc): raise StateError("Instruction expired")
        key=self._key(p['payer_key_id'],p['payer_id'],"PAYER")
        verify_payload(key['public_key'],p,sig)
        with self.db:
            existing=self.db.execute("SELECT instruction_id,payload_json,payer_signature FROM instructions WHERE idempotency_key=?",(p['idempotency_key'],)).fetchone()
            if existing:
                if existing['payload_json'] != canonical_bytes(p).decode() or existing['payer_signature'] != sig:
                    raise IntegrityError("Idempotency key was already used for a different signed instruction")
                return existing['instruction_id']
            self.db.execute("INSERT INTO instructions(instruction_id,idempotency_key,obligor_id,payer_id,debit_account,payee_id,credit_account,amount_minor,denomination,nonce,issued_at,expires_at,payload_json,payer_key_id,payer_signature,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PENDING_ACCEPTANCE')",
              (p['instruction_id'],p['idempotency_key'],p['obligor_id'],p['payer_id'],p['debit_account'],p['payee_id'],p['credit_account'],p['amount_minor'],p['denomination'],p['nonce'],p['issued_at'],p['expires_at'],canonical_bytes(p).decode(),p['payer_key_id'],sig))
            self.db.execute("INSERT INTO nonces VALUES(?,?,?)",(p['payer_id'],p['nonce'],p['instruction_id']))
        return p['instruction_id']

    def accept_and_settle_internal(self, instruction_id: str, acceptor_key_id: str, acceptor_private_key_b64: str):
        with self.db:
            ins=self.db.execute("SELECT * FROM instructions WHERE instruction_id=?",(instruction_id,)).fetchone()
            if not ins: raise ValueError("instruction not found")
            if ins['status']=="SETTLED_INTERNAL": return self.receipt(instruction_id)
            if ins['status']!="PENDING_ACCEPTANCE": raise StateError("instruction cannot be accepted from current state")
            if datetime.fromisoformat(ins['expires_at'].replace('Z','+00:00')) <= datetime.now(timezone.utc): raise StateError("instruction expired")
            k=self._key(acceptor_key_id,ins['payee_id'],"PAYEE_ACCEPTOR")
            acceptance={"instruction_id":instruction_id,"accepted_by":ins['payee_id'],"accepted_at":utc_now(),"payer_signature_sha256":hashlib.sha256(ins['payer_signature'].encode()).hexdigest()}
            accept_sig=sign_payload(acceptor_private_key_b64,acceptance)
            verify_payload(k['public_key'],acceptance,accept_sig)
            debit=self.balance(ins['debit_account'],ins['denomination'])
            if debit < ins['amount_minor']: raise InsufficientFunds("Insufficient internally recorded available balance")
            self.db.execute("UPDATE instructions SET status='ACCEPTED',accepted_at=?,accepted_by_key_id=?,acceptance_signature=? WHERE instruction_id=?",(acceptance['accepted_at'],acceptor_key_id,accept_sig,instruction_id))
            self._append_entry(instruction_id,ins['debit_account'],'DEBIT',ins['amount_minor'],ins['denomination'])
            self._append_entry(instruction_id,ins['credit_account'],'CREDIT',ins['amount_minor'],ins['denomination'])
            self.db.execute("UPDATE instructions SET status='SETTLED_INTERNAL',settled_at=? WHERE instruction_id=?",(utc_now(),instruction_id))
        return self.receipt(instruction_id)

    def _append_entry(self, instruction_id, account_id, direction, amount, denomination):
        prev=self.db.execute("SELECT entry_hash FROM journal ORDER BY sequence DESC LIMIT 1").fetchone()
        previous=prev['entry_hash'] if prev else "0"*64
        entry={"entry_id":str(uuid.uuid4()),"instruction_id":instruction_id,"account_id":account_id,"direction":direction,"amount_minor":amount,"denomination":denomination,"previous_hash":previous,"created_at":utc_now()}
        digest=hashlib.sha256(canonical_bytes(entry)).hexdigest()
        self.db.execute("INSERT INTO journal(entry_id,instruction_id,account_id,direction,amount_minor,denomination,previous_hash,entry_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(entry['entry_id'],instruction_id,account_id,direction,amount,denomination,previous,digest,entry['created_at']))

    def balance(self, account_id: str, denomination: str) -> int:
        acct=self.db.execute("SELECT denomination,status FROM accounts WHERE account_id=?",(account_id,)).fetchone()
        if not acct or acct['denomination']!=denomination: raise ValueError("unknown account or denomination mismatch")
        rows=self.db.execute("SELECT direction,amount_minor FROM journal WHERE account_id=?",(account_id,)).fetchall()
        return sum(r['amount_minor'] if r['direction']=='CREDIT' else -r['amount_minor'] for r in rows)

    def verify_journal(self) -> dict[str, Any]:
        rows=self.db.execute("SELECT * FROM journal ORDER BY sequence").fetchall(); previous="0"*64
        for row in rows:
            entry={"entry_id":row['entry_id'],"instruction_id":row['instruction_id'],"account_id":row['account_id'],"direction":row['direction'],"amount_minor":row['amount_minor'],"denomination":row['denomination'],"previous_hash":row['previous_hash'],"created_at":row['created_at']}
            digest=hashlib.sha256(canonical_bytes(entry)).hexdigest()
            if row['previous_hash']!=previous or row['entry_hash']!=digest: raise IntegrityError(f"journal chain failed at sequence {row['sequence']}")
            previous=row['entry_hash']
        ids=self.db.execute("SELECT DISTINCT instruction_id,denomination FROM journal").fetchall()
        for x in ids:
            totals=self.db.execute("SELECT direction,SUM(amount_minor) n FROM journal WHERE instruction_id=? AND denomination=? GROUP BY direction",(x['instruction_id'],x['denomination'])).fetchall()
            sums={r['direction']:r['n'] for r in totals}
            if sums.get('DEBIT',0)!=sums.get('CREDIT',0): raise IntegrityError("unbalanced journal transaction")
        return {"valid":True,"entries":len(rows),"head":previous}

    def receipt(self, instruction_id: str):
        row=self.db.execute("SELECT * FROM instructions WHERE instruction_id=?",(instruction_id,)).fetchone()
        if not row: raise ValueError("instruction not found")
        return {"instruction_id":instruction_id,"status":row['status'],"amount_minor":row['amount_minor'],"denomination":row['denomination'],"payer_id":row['payer_id'],"payee_id":row['payee_id'],"obligor_id":row['obligor_id'],"debit_account":row['debit_account'],"credit_account":row['credit_account'],"settled_at":row['settled_at'],"external_settlement_status":"NOT_INITIATED","external_receipt_verified":False}
