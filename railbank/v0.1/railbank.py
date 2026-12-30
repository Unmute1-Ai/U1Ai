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
from signing_v2 import SigningV2Error, sign_payload_v2, verify_payload_v2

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

def sign_instruction_payload(private_b64: str, payload: dict[str, Any]) -> str:
    version = payload.get("version")
    if version == "u1r/1":
        return sign_payload(private_b64, payload)
    if version == "u1r/2":
        try:
            return sign_payload_v2(private_b64, payload)
        except SigningV2Error as exc:
            raise IntegrityError(str(exc)) from exc
    raise IntegrityError("Unsupported instruction signing version")

def verify_instruction_payload(public_b64: str, payload: dict[str, Any], signature_b64: str) -> None:
    version = payload.get("version")
    if version == "u1r/1":
        verify_payload(public_b64, payload, signature_b64)
        return
    if version == "u1r/2":
        try:
            verify_payload_v2(public_b64, payload, signature_b64)
            return
        except SigningV2Error as exc:
            raise IntegrityError(str(exc)) from exc
    raise IntegrityError("Unsupported instruction signing version")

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
          FOREIGN KEY(account_id) REFERENCES accounts(account_id));
        CREATE TABLE IF NOT EXISTS external_evidence(
          evidence_id TEXT PRIMARY KEY, instruction_id TEXT NOT NULL, evidence_type TEXT NOT NULL,
          reference TEXT NOT NULL, verified_by TEXT NOT NULL, verified_at TEXT NOT NULL,
          evidence_hash TEXT NOT NULL, FOREIGN KEY(instruction_id) REFERENCES instructions(instruction_id));
        CREATE TABLE IF NOT EXISTS funding_evidence(
          funding_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
          proposer_id TEXT NOT NULL, approver_id TEXT, asset_account TEXT NOT NULL,
          customer_account TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
          denomination TEXT NOT NULL, evidence_type TEXT NOT NULL, external_reference TEXT NOT NULL,
          evidence_sha256 TEXT NOT NULL, proposed_at TEXT NOT NULL, status TEXT NOT NULL,
          operator_key_id TEXT NOT NULL, operator_signature TEXT NOT NULL,
          approved_at TEXT, auditor_key_id TEXT, auditor_signature TEXT,
          FOREIGN KEY(asset_account) REFERENCES accounts(account_id),
          FOREIGN KEY(customer_account) REFERENCES accounts(account_id),
          FOREIGN KEY(operator_key_id) REFERENCES keys(key_id),
          FOREIGN KEY(auditor_key_id) REFERENCES keys(key_id));
        CREATE TRIGGER IF NOT EXISTS journal_no_update BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        PRAGMA user_version=2;
        """)
        # Journal source IDs now cover both payment instructions and funding records.
        # Migrate older SQLite files without discarding existing journal rows.
        journal_fks=self.db.execute("PRAGMA foreign_key_list(journal)").fetchall()
        if any(row["from"] == "instruction_id" for row in journal_fks):
            self.db.execute("PRAGMA foreign_keys=OFF")
            self.db.executescript("""
              DROP TRIGGER IF EXISTS journal_no_update;
              DROP TRIGGER IF EXISTS journal_no_delete;
              ALTER TABLE journal RENAME TO journal_legacy;
              CREATE TABLE journal(
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, entry_id TEXT NOT NULL UNIQUE,
                instruction_id TEXT NOT NULL, account_id TEXT NOT NULL,
                direction TEXT NOT NULL CHECK(direction IN ('DEBIT','CREDIT')),
                amount_minor INTEGER NOT NULL CHECK(amount_minor>0), denomination TEXT NOT NULL,
                previous_hash TEXT NOT NULL, entry_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
                FOREIGN KEY(account_id) REFERENCES accounts(account_id));
              INSERT INTO journal SELECT * FROM journal_legacy ORDER BY sequence;
              DROP TABLE journal_legacy;
              CREATE TRIGGER journal_no_update BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
              CREATE TRIGGER journal_no_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
            """)
            self.db.execute("PRAGMA foreign_keys=ON")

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
                         expires_at: str, payer_key_id: str, payer_private_key_b64: str,
                         version: str = "u1r/1") -> dict[str, Any]:
        if type(amount_minor) is not int or amount_minor <= 0 or type(nonce) is not int or nonce <= 0:
            raise ValueError("amount and nonce must be positive integers")
        if version not in {"u1r/1", "u1r/2"}:
            raise ValueError("unsupported instruction signing version")
        debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(debit_account,)).fetchone()
        credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(credit_account,)).fetchone()
        if not debit or not credit: raise ValueError("both accounts must exist")
        if debit['owner_id'] != payer_id or credit['owner_id'] != payee_id: raise AuthorizationError("Account owner does not match payer/payee")
        if debit['denomination'] != denomination or credit['denomination'] != denomination: raise ValueError("denomination mismatch; no implicit conversion")
        if debit['status']!='OPEN' or credit['status']!='OPEN': raise StateError("account is not open")
        key=self._key(payer_key_id,payer_id,"PAYER")
        payload={"version":version,"instruction_id":"urn:uuid:"+str(uuid.uuid4()),
          "idempotency_key":idempotency_key,"obligor_id":obligor_id,"payer_id":payer_id,
          "debit_account":debit_account,"payee_id":payee_id,"credit_account":credit_account,
          "amount_minor":amount_minor,"denomination":denomination,"nonce":nonce,
          "issued_at":utc_now(),"expires_at":expires_at,"payer_key_id":payer_key_id}
        signature=sign_instruction_payload(payer_private_key_b64,payload)
        verify_instruction_payload(key['public_key'],payload,signature)
        return {"payload":payload,"payer_signature":signature}

    def submit_instruction(self, signed: dict[str, Any]):
        p=signed['payload']; sig=signed['payer_signature']
        required={"version","instruction_id","idempotency_key","obligor_id","payer_id","debit_account","payee_id","credit_account","amount_minor","denomination","nonce","issued_at","expires_at","payer_key_id"}
        if set(p)!=required or p['version'] not in {"u1r/1", "u1r/2"}:
            raise IntegrityError("Unexpected, incomplete, or unsupported signed payload")
        if type(p["amount_minor"]) is not int or p["amount_minor"] <= 0 or type(p["nonce"]) is not int or p["nonce"] <= 0:
            raise IntegrityError("Amount and nonce must be positive integers")
        if not all(isinstance(p[k], str) and p[k] for k in ("instruction_id", "idempotency_key", "obligor_id", "payer_id", "debit_account", "payee_id", "credit_account", "denomination", "issued_at", "expires_at", "payer_key_id")):
            raise IntegrityError("Signed payload contains missing or invalid identifiers")
        try:
            expires = datetime.fromisoformat(p['expires_at'].replace('Z','+00:00'))
            issued = datetime.fromisoformat(p['issued_at'].replace('Z','+00:00'))
        except (TypeError, ValueError) as exc:
            raise IntegrityError("Instruction timestamps must be valid ISO-8601 values") from exc
        if expires.tzinfo is None or issued.tzinfo is None or expires <= datetime.now(timezone.utc) or expires <= issued:
            raise StateError("Instruction expired or has invalid timestamp ordering")
        key=self._key(p['payer_key_id'],p['payer_id'],"PAYER")
        verify_instruction_payload(key['public_key'],p,sig)
        debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(p["debit_account"],)).fetchone()
        credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(p["credit_account"],)).fetchone()
        if not debit or not credit:
            raise StateError("Instruction account does not exist")
        if debit["owner_id"] != p["payer_id"] or credit["owner_id"] != p["payee_id"]:
            raise AuthorizationError("Signed instruction account ownership mismatch")
        if debit["denomination"] != p["denomination"] or credit["denomination"] != p["denomination"]:
            raise IntegrityError("Signed instruction denomination mismatch")
        if debit["status"] != "OPEN" or credit["status"] != "OPEN":
            raise StateError("Instruction account is not open")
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
            instruction_payload=json.loads(ins["payload_json"])
            acceptance={"instruction_id":instruction_id,"accepted_by":ins['payee_id'],"accepted_at":utc_now(),"payer_signature_sha256":hashlib.sha256(ins['payer_signature'].encode()).hexdigest()}
            if instruction_payload["version"] == "u1r/1":
                # Preserve the historical u1r/1 acceptance payload byte-for-byte.
                accept_sig=sign_payload(acceptor_private_key_b64,acceptance)
                verify_payload(k['public_key'],acceptance,accept_sig)
            else:
                acceptance={"version":"u1r/2",**acceptance}
                accept_sig=sign_instruction_payload(acceptor_private_key_b64,acceptance)
                verify_instruction_payload(k['public_key'],acceptance,accept_sig)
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
        if acct['status'] != 'OPEN': raise StateError("account is not open")
        kind=self.db.execute("SELECT account_kind FROM accounts WHERE account_id=?",(account_id,)).fetchone()['account_kind']
        if kind == "ASSET":
            return sum(r['amount_minor'] if r['direction']=='DEBIT' else -r['amount_minor'] for r in rows)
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
        # Re-verify funding proposal and approval signatures from their persisted source fields.
        funding_rows=self.db.execute("SELECT * FROM funding_evidence ORDER BY proposed_at,funding_id").fetchall()
        for item in funding_rows:
            operator=self.db.execute("SELECT * FROM keys WHERE key_id=?",(item["operator_key_id"],)).fetchone()
            if not operator or operator["owner_id"] != item["proposer_id"] or operator["role"] != "OPERATOR":
                raise IntegrityError("funding operator key ownership/role record is invalid")
            proposal={"version":"u1r/funding-1","funding_id":item["funding_id"],
              "idempotency_key":item["idempotency_key"],"proposer_id":item["proposer_id"],
              "asset_account":item["asset_account"],"customer_account":item["customer_account"],
              "amount_minor":item["amount_minor"],"denomination":item["denomination"],
              "evidence_type":item["evidence_type"],"external_reference":item["external_reference"],
              "evidence_sha256":item["evidence_sha256"],"proposed_at":item["proposed_at"],
              "operator_key_id":item["operator_key_id"]}
            verify_payload(operator["public_key"],proposal,item["operator_signature"])
            funding_entries=self.db.execute("SELECT * FROM journal WHERE instruction_id=?",(item["funding_id"],)).fetchall()
            if item["status"] == "PENDING_REVIEW":
                if funding_entries:
                    raise IntegrityError("pending funding proposal has journal entries")
                continue
            if item["status"] != "INTERNAL_REVIEW_APPROVED_POSTED":
                raise IntegrityError("unknown funding evidence state")
            auditor=self.db.execute("SELECT * FROM keys WHERE key_id=?",(item["auditor_key_id"],)).fetchone()
            if (not auditor or auditor["owner_id"] != item["approver_id"] or auditor["role"] != "AUDITOR"
                or item["approver_id"] == item["proposer_id"]):
                raise IntegrityError("funding auditor key ownership/role record is invalid")
            approval={"funding_id":item["funding_id"],"auditor_id":item["approver_id"],
              "approved_at":item["approved_at"],"evidence_sha256":item["evidence_sha256"],
              "operator_signature_sha256":hashlib.sha256(item["operator_signature"].encode()).hexdigest()}
            verify_payload(auditor["public_key"],approval,item["auditor_signature"])
            if len(funding_entries) != 2:
                raise IntegrityError("approved funding must have exactly two journal entries")
            expected={(item["asset_account"],"DEBIT"),(item["customer_account"],"CREDIT")}
            actual={(entry["account_id"],entry["direction"]) for entry in funding_entries}
            if actual != expected or any(entry["amount_minor"] != item["amount_minor"] or entry["denomination"] != item["denomination"] for entry in funding_entries):
                raise IntegrityError("funding journal entries do not match approved evidence")

        return {"valid":True,"entries":len(rows),"head":previous}


    def propose_funding(self, *, idempotency_key: str, proposer_id: str,
                        asset_account: str, customer_account: str, amount_minor: int,
                        denomination: str, evidence_type: str, external_reference: str,
                        evidence_sha256: str, operator_key_id: str,
                        operator_private_key_b64: str) -> str:
        """Record funding evidence for independent review; does not itself verify cash."""
        if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
            raise ValueError("amount_minor must be a positive integer")
        if len(evidence_sha256) != 64 or any(c not in "0123456789abcdef" for c in evidence_sha256):
            raise ValueError("evidence_sha256 must be a lowercase SHA-256 hex digest")
        if not all([idempotency_key, proposer_id, evidence_type, external_reference]):
            raise ValueError("funding evidence fields are required")
        asset=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(asset_account,)).fetchone()
        customer=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(customer_account,)).fetchone()
        if not asset or not customer: raise ValueError("funding accounts must exist")
        if asset["account_kind"] != "ASSET" or customer["account_kind"] != "CUSTOMER":
            raise StateError("funding requires an ASSET debit account and CUSTOMER credit account")
        if asset["denomination"] != denomination or customer["denomination"] != denomination:
            raise ValueError("denomination mismatch; no implicit conversion")
        if asset["status"] != "OPEN" or customer["status"] != "OPEN":
            raise StateError("funding account is not open")
        key=self._key(operator_key_id,proposer_id,"OPERATOR")
        prior=self.db.execute("SELECT * FROM funding_evidence WHERE idempotency_key=?",(idempotency_key,)).fetchone()
        if prior:
            same=(prior["proposer_id"]==proposer_id and prior["asset_account"]==asset_account
              and prior["customer_account"]==customer_account and prior["amount_minor"]==amount_minor
              and prior["denomination"]==denomination and prior["evidence_type"]==evidence_type
              and prior["external_reference"]==external_reference and prior["evidence_sha256"]==evidence_sha256
              and prior["operator_key_id"]==operator_key_id)
            if not same: raise IntegrityError("Funding idempotency key reused with different evidence")
            return prior["funding_id"]
        funding_id="urn:uuid:"+str(uuid.uuid4())
        payload={"version":"u1r/funding-1","funding_id":funding_id,"idempotency_key":idempotency_key,
          "proposer_id":proposer_id,"asset_account":asset_account,"customer_account":customer_account,
          "amount_minor":amount_minor,"denomination":denomination,"evidence_type":evidence_type,
          "external_reference":external_reference,"evidence_sha256":evidence_sha256,
          "proposed_at":utc_now(),"operator_key_id":operator_key_id}
        signature=sign_payload(operator_private_key_b64,payload)
        verify_payload(key["public_key"],payload,signature)
        with self.db:
            prior=self.db.execute("SELECT * FROM funding_evidence WHERE idempotency_key=?",(idempotency_key,)).fetchone()
            if prior:
                same=(prior["proposer_id"]==proposer_id and prior["asset_account"]==asset_account
                  and prior["customer_account"]==customer_account and prior["amount_minor"]==amount_minor
                  and prior["denomination"]==denomination and prior["evidence_type"]==evidence_type
                  and prior["external_reference"]==external_reference and prior["evidence_sha256"]==evidence_sha256
                  and prior["operator_key_id"]==operator_key_id)
                if not same: raise IntegrityError("Funding idempotency key reused with different evidence")
                return prior["funding_id"]
            self.db.execute("""INSERT INTO funding_evidence(
              funding_id,idempotency_key,proposer_id,asset_account,customer_account,amount_minor,
              denomination,evidence_type,external_reference,evidence_sha256,proposed_at,status,
              operator_key_id,operator_signature) VALUES(?,?,?,?,?,?,?,?,?,?,?,'PENDING_REVIEW',?,?)""",
              (funding_id,idempotency_key,proposer_id,asset_account,customer_account,amount_minor,
               denomination,evidence_type,external_reference,evidence_sha256,payload["proposed_at"],
               operator_key_id,signature))
        return funding_id

    def approve_funding(self, funding_id: str, auditor_id: str, auditor_key_id: str,
                        auditor_private_key_b64: str) -> dict[str, Any]:
        """Dual-control approval posts internal books; it is not a bank/provider attestation."""
        with self.db:
            item=self.db.execute("SELECT * FROM funding_evidence WHERE funding_id=?",(funding_id,)).fetchone()
            if not item: raise ValueError("funding proposal not found")
            if item["status"] == "INTERNAL_REVIEW_APPROVED_POSTED":
                return self.funding_receipt(funding_id)
            if item["status"] != "PENDING_REVIEW": raise StateError("funding proposal is not pending review")
            if auditor_id == item["proposer_id"]:
                raise AuthorizationError("funding proposer cannot approve their own evidence")
            key=self._key(auditor_key_id,auditor_id,"AUDITOR")
            approval={"funding_id":funding_id,"auditor_id":auditor_id,"approved_at":utc_now(),
              "evidence_sha256":item["evidence_sha256"],"operator_signature_sha256":hashlib.sha256(item["operator_signature"].encode()).hexdigest()}
            signature=sign_payload(auditor_private_key_b64,approval)
            verify_payload(key["public_key"],approval,signature)
            self.db.execute("UPDATE funding_evidence SET approver_id=?,approved_at=?,auditor_key_id=?,auditor_signature=?,status='INTERNAL_REVIEW_APPROVED_POSTED' WHERE funding_id=?",
              (auditor_id,approval["approved_at"],auditor_key_id,signature,funding_id))
            self._append_funding_entry(funding_id,item["asset_account"],"DEBIT",item["amount_minor"],item["denomination"])
            self._append_funding_entry(funding_id,item["customer_account"],"CREDIT",item["amount_minor"],item["denomination"])
        return self.funding_receipt(funding_id)

    def _append_funding_entry(self, funding_id: str, account_id: str, direction: str,
                              amount: int, denomination: str) -> None:
        prev=self.db.execute("SELECT entry_hash FROM journal ORDER BY sequence DESC LIMIT 1").fetchone()
        previous=prev["entry_hash"] if prev else "0"*64
        entry={"entry_id":str(uuid.uuid4()),"instruction_id":funding_id,"account_id":account_id,
          "direction":direction,"amount_minor":amount,"denomination":denomination,
          "previous_hash":previous,"created_at":utc_now()}
        digest=hashlib.sha256(canonical_bytes(entry)).hexdigest()
        self.db.execute("INSERT INTO journal(entry_id,instruction_id,account_id,direction,amount_minor,denomination,previous_hash,entry_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
          (entry["entry_id"],funding_id,account_id,direction,amount,denomination,previous,digest,entry["created_at"]))

    def funding_receipt(self, funding_id: str) -> dict[str, Any]:
        row=self.db.execute("SELECT * FROM funding_evidence WHERE funding_id=?",(funding_id,)).fetchone()
        if not row: raise ValueError("funding proposal not found")
        return {"funding_id":funding_id,"status":row["status"],"amount_minor":row["amount_minor"],
          "denomination":row["denomination"],"asset_account":row["asset_account"],
          "customer_account":row["customer_account"],"evidence_type":row["evidence_type"],
          "external_reference":row["external_reference"],"evidence_sha256":row["evidence_sha256"],
          "proposer_id":row["proposer_id"],"approver_id":row["approver_id"],
          "internal_posted":row["status"]=="INTERNAL_REVIEW_APPROVED_POSTED",
          "external_cash_verified":False,
          "note":"Dual approval records an internal evidence-review decision; it does not independently authenticate the underlying provider record or prove cash availability."}

    def receipt(self, instruction_id: str):
        row=self.db.execute("SELECT * FROM instructions WHERE instruction_id=?",(instruction_id,)).fetchone()
        if not row: raise ValueError("instruction not found")
        return {"instruction_id":instruction_id,"status":row['status'],"amount_minor":row['amount_minor'],"denomination":row['denomination'],"payer_id":row['payer_id'],"payee_id":row['payee_id'],"obligor_id":row['obligor_id'],"debit_account":row['debit_account'],"credit_account":row['credit_account'],"settled_at":row['settled_at'],"external_settlement_status":"NOT_INITIATED","external_receipt_verified":False}
