"""U1 RailBank Core v0.1.0 - auditable internal ledger primitives.
This package records signed instructions and internal book entries. It does NOT
connect to banks, transmit money, custody funds, or prove an obligation exists.
"""
from __future__ import annotations
import base64, hashlib, json, sqlite3, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization
from signing_v2 import canonical_bytes_v2, sign_payload_v2, verify_payload_v2, sign_funding_payload_v2, verify_funding_payload_v2, SigningV2Error

SCHEMA_VERSION = 2
DOMAIN = b"U1-RAILBANK-INSTRUCTION-v1\\x00"

class RailBankError(Exception): pass
class AuthorizationError(RailBankError): pass
class IntegrityError(RailBankError): pass
class InsufficientFunds(RailBankError): pass
class StateError(RailBankError): pass

def canonical_bytes(value: dict[str, Any]) -> bytes:
    if isinstance(value, dict) and value.get("version") == "u1r/2":
        return canonical_bytes_v2(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def new_keypair() -> tuple[str, str]:
    private = Ed25519PrivateKey.generate()
    pub = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    prv = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return base64.b64encode(prv).decode(), base64.b64encode(pub).decode()

def sign_payload(private_b64: str, payload: dict[str, Any]) -> str:
    if payload.get("version") == "u1r/2":
        try:
            return sign_payload_v2(private_b64, payload)
        except SigningV2Error as exc:
            raise IntegrityError(str(exc)) from exc
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_b64))
    return base64.b64encode(key.sign(DOMAIN + canonical_bytes(payload))).decode()

def verify_payload(public_b64: str, payload: dict[str, Any], signature_b64: str) -> None:
    try:
        if payload.get("version") == "u1r/2":
            verify_payload_v2(public_b64, payload, signature_b64)
            return
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(
            base64.b64decode(signature_b64), DOMAIN + canonical_bytes(payload))
    except (InvalidSignature, ValueError, TypeError, SigningV2Error) as exc:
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
          signing_version TEXT NOT NULL DEFAULT 'u1r/funding-1',
          FOREIGN KEY(asset_account) REFERENCES accounts(account_id),
          FOREIGN KEY(customer_account) REFERENCES accounts(account_id),
          FOREIGN KEY(operator_key_id) REFERENCES keys(key_id),
          FOREIGN KEY(auditor_key_id) REFERENCES keys(key_id));
        CREATE TRIGGER IF NOT EXISTS journal_no_update BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS journal_no_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'journal is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS funding_no_delete BEFORE DELETE ON funding_evidence BEGIN SELECT RAISE(ABORT,'funding evidence is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS funding_proposal_immutable BEFORE UPDATE OF
          funding_id,idempotency_key,proposer_id,asset_account,customer_account,amount_minor,
          denomination,evidence_type,external_reference,evidence_sha256,proposed_at,
          operator_key_id,operator_signature,signing_version ON funding_evidence
          BEGIN SELECT RAISE(ABORT,'funding proposal evidence is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS funding_approval_once BEFORE UPDATE ON funding_evidence
          WHEN OLD.status IN ('VERIFIED_POSTED','INTERNAL_REVIEW_APPROVED_POSTED')
          BEGIN SELECT RAISE(ABORT,'funding approval is immutable'); END;
        PRAGMA user_version=2;
        """)
        funding_columns={row["name"] for row in self.db.execute("PRAGMA table_info(funding_evidence)").fetchall()}
        if "signing_version" not in funding_columns:
            self.db.execute("ALTER TABLE funding_evidence ADD COLUMN signing_version TEXT NOT NULL DEFAULT 'u1r/funding-1'")
        # Recreate after ALTER so legacy databases protect the newly added version field too.
        self.db.executescript("""
          DROP TRIGGER IF EXISTS funding_proposal_immutable;
          CREATE TRIGGER funding_proposal_immutable BEFORE UPDATE OF
            funding_id,idempotency_key,proposer_id,asset_account,customer_account,amount_minor,
            denomination,evidence_type,external_reference,evidence_sha256,proposed_at,
            operator_key_id,operator_signature,signing_version ON funding_evidence
            BEGIN SELECT RAISE(ABORT,'funding proposal evidence is immutable'); END;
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
        if account_kind not in {"ASSET", "CUSTOMER"}:
            raise ValueError("v0.2 supports only ASSET and CUSTOMER account kinds")
        with self.db:
            self.db.execute("INSERT INTO accounts VALUES(?,?,?,?,?,?)", (account_id, owner_id, denomination, account_kind, "OPEN", utc_now()))

    def register_key(self, key_id: str, owner_id: str, role: str, public_key_b64: str):
        if not all([key_id, owner_id, public_key_b64]): raise ValueError("key fields required")
        if role not in {"PAYER", "PAYEE_ACCEPTOR", "OPERATOR", "AUDITOR"}: raise ValueError("unsupported key role")
        try:
            raw=base64.b64decode(public_key_b64, validate=True)
            Ed25519PublicKey.from_public_bytes(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid Ed25519 public key encoding") from exc
        with self.db:
            self.db.execute("INSERT INTO keys VALUES(?,?,?,?,?,?)", (key_id, owner_id, role, public_key_b64, "ACTIVE", utc_now()))

    def revoke_key(self, key_id: str):
        with self.db:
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
                         version: str = "u1r/2") -> dict[str, Any]:
        if version not in {"u1r/1", "u1r/2"}: raise ValueError("unsupported instruction signing version")
        if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
            raise ValueError("amount_minor must be a positive integer")
        if not isinstance(nonce, int) or isinstance(nonce, bool) or nonce <= 0:
            raise ValueError("nonce must be a positive integer")
        debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(debit_account,)).fetchone()
        credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(credit_account,)).fetchone()
        if not debit or not credit: raise ValueError("both accounts must exist")
        if debit['owner_id'] != payer_id or credit['owner_id'] != payee_id: raise AuthorizationError("Account owner does not match payer/payee")
        if debit['denomination'] != denomination or credit['denomination'] != denomination: raise ValueError("denomination mismatch; no implicit conversion")
        if debit['status']!='OPEN' or credit['status']!='OPEN': raise StateError("account is not open")
        if debit["account_kind"] != "CUSTOMER" or credit["account_kind"] != "CUSTOMER":
            raise StateError("v0.2 payment instructions require CUSTOMER accounts on both sides")
        try:
            expiry=datetime.fromisoformat(expires_at.replace("Z","+00:00"))
        except (AttributeError, ValueError) as exc:
            raise ValueError("expires_at must be an ISO-8601 timestamp") from exc
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
            raise ValueError("expires_at must be future and timezone-aware")
        key=self._key(payer_key_id,payer_id,"PAYER")
        payload={"version":version,"instruction_id":"urn:uuid:"+str(uuid.uuid4()),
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
        if set(p)!=required or p['version'] not in {"u1r/1", "u1r/2"}:
            raise IntegrityError("Unexpected, incomplete, or unsupported signed payload version")
        if not isinstance(p["amount_minor"], int) or isinstance(p["amount_minor"], bool) or p["amount_minor"] <= 0:
            raise IntegrityError("amount_minor must be a positive integer")
        if not isinstance(p["nonce"], int) or isinstance(p["nonce"], bool) or p["nonce"] <= 0:
            raise IntegrityError("nonce must be a positive integer")
        try:
            expiry=datetime.fromisoformat(p['expires_at'].replace('Z','+00:00'))
        except (TypeError, ValueError) as exc:
            raise IntegrityError("Invalid expires_at timestamp") from exc
        if expiry.tzinfo is None:
            raise IntegrityError("expires_at must include a timezone")
        try:
            issued=datetime.fromisoformat(p["issued_at"].replace("Z","+00:00"))
        except (AttributeError, ValueError) as exc:
            raise IntegrityError("Invalid issued_at timestamp") from exc
        if issued.tzinfo is None:
            raise IntegrityError("issued_at must include a timezone")
        if issued > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise IntegrityError("issued_at is too far in the future")
        if expiry <= issued:
            raise IntegrityError("expires_at must be later than issued_at")
        if expiry <= datetime.now(timezone.utc): raise StateError("Instruction expired")
        key=self._key(p['payer_key_id'],p['payer_id'],"PAYER")
        verify_payload(key['public_key'],p,sig)
        debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(p["debit_account"],)).fetchone()
        credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(p["credit_account"],)).fetchone()
        if not debit or not credit:
            raise AuthorizationError("Instruction references an unknown account")
        if debit["owner_id"] != p["payer_id"] or credit["owner_id"] != p["payee_id"]:
            raise AuthorizationError("Instruction account owner does not match signed payer/payee")
        if debit["denomination"] != p["denomination"] or credit["denomination"] != p["denomination"]:
            raise IntegrityError("Instruction denomination does not match both accounts")
        if debit["status"] != "OPEN" or credit["status"] != "OPEN":
            raise StateError("Instruction account is not open")
        if debit["account_kind"] != "CUSTOMER" or credit["account_kind"] != "CUSTOMER":
            raise StateError("v0.2 payment instructions require CUSTOMER accounts on both sides")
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
        if acct['status'] != 'OPEN': raise StateError("account is not open")
        kind=self.db.execute("SELECT account_kind FROM accounts WHERE account_id=?",(account_id,)).fetchone()['account_kind']
        if kind == "ASSET":
            return sum(r['amount_minor'] if r['direction']=='DEBIT' else -r['amount_minor'] for r in rows)
        return sum(r['amount_minor'] if r['direction']=='CREDIT' else -r['amount_minor'] for r in rows)

    def verify_journal(self) -> dict[str, Any]:
        self.verify_funding_evidence()
        rows=self.db.execute("SELECT * FROM journal ORDER BY sequence").fetchall()
        previous="0"*64
        for row in rows:
            entry={"entry_id":row['entry_id'],"instruction_id":row['instruction_id'],"account_id":row['account_id'],"direction":row['direction'],"amount_minor":row['amount_minor'],"denomination":row['denomination'],"previous_hash":row['previous_hash'],"created_at":row['created_at']}
            digest=hashlib.sha256(canonical_bytes(entry)).hexdigest()
            if row['previous_hash']!=previous or row['entry_hash']!=digest:
                raise IntegrityError(f"journal chain failed at sequence {row['sequence']}")
            previous=row['entry_hash']

        sources={}
        for row in self.db.execute("SELECT * FROM instructions").fetchall():
            sources[row["instruction_id"]]=("instruction",row)
        for row in self.db.execute("SELECT * FROM funding_evidence").fetchall():
            if row["funding_id"] in sources:
                raise IntegrityError("journal source identifier collision")
            sources[row["funding_id"]]=("funding",row)

        journal_sources={row["instruction_id"] for row in rows}
        if not journal_sources.issubset(sources):
            raise IntegrityError("journal contains an orphan source identifier")

        for source_id,(kind,source) in sources.items():
            entries=[r for r in rows if r["instruction_id"]==source_id]
            if kind=="instruction":
                debit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(source["debit_account"],)).fetchone()
                credit=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(source["credit_account"],)).fetchone()
                if (not debit or not credit or debit["owner_id"] != source["payer_id"]
                    or credit["owner_id"] != source["payee_id"]
                    or debit["denomination"] != source["denomination"]
                    or credit["denomination"] != source["denomination"]
                    or debit["account_kind"] != "CUSTOMER" or credit["account_kind"] != "CUSTOMER"):
                    raise IntegrityError("Instruction account metadata no longer matches signed instruction")
                posted=source["status"]=="SETTLED_INTERNAL"
                expected=[
                    (source["debit_account"],"DEBIT",source["amount_minor"],source["denomination"]),
                    (source["credit_account"],"CREDIT",source["amount_minor"],source["denomination"]),
                ]
                if source["status"] not in {"PENDING_ACCEPTANCE","SETTLED_INTERNAL"}:
                    raise IntegrityError("instruction has an unknown persisted state")
            else:
                posted=source["status"] in {"VERIFIED_POSTED","INTERNAL_REVIEW_APPROVED_POSTED"}
                expected=[
                    (source["asset_account"],"DEBIT",source["amount_minor"],source["denomination"]),
                    (source["customer_account"],"CREDIT",source["amount_minor"],source["denomination"]),
                ]
                if source["status"] not in {"PENDING_REVIEW","VERIFIED_POSTED","INTERNAL_REVIEW_APPROVED_POSTED"}:
                    raise IntegrityError("funding evidence has an unknown persisted state")
            actual=sorted((r["account_id"],r["direction"],r["amount_minor"],r["denomination"]) for r in entries)
            expected=sorted(expected) if posted else []
            if actual != expected:
                raise IntegrityError(f"journal entries do not match source state for {source_id}")

        ids=self.db.execute("SELECT DISTINCT instruction_id,denomination FROM journal").fetchall()
        for x in ids:
            totals=self.db.execute("SELECT direction,SUM(amount_minor) n FROM journal WHERE instruction_id=? AND denomination=? GROUP BY direction",(x['instruction_id'],x['denomination'])).fetchall()
            sums={r['direction']:r['n'] for r in totals}
            if sums.get('DEBIT',0)!=sums.get('CREDIT',0):
                raise IntegrityError("unbalanced journal transaction")
        return {"valid":True,"entries":len(rows),"head":previous}


    def _sign_funding(self, private_key_b64: str, payload: dict[str, Any]) -> str:
        if payload.get("version") == "u1r/funding/2":
            try:
                return sign_funding_payload_v2(private_key_b64,payload)
            except SigningV2Error as exc:
                raise IntegrityError(str(exc)) from exc
        return sign_payload(private_key_b64,payload)

    def _verify_funding(self, public_key_b64: str, payload: dict[str, Any], signature: str) -> None:
        if payload.get("version") == "u1r/funding/2":
            try:
                verify_funding_payload_v2(public_key_b64,payload,signature)
                return
            except SigningV2Error as exc:
                raise IntegrityError(str(exc)) from exc
        verify_payload(public_key_b64,payload,signature)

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
        payload={"version":"u1r/funding/2","funding_id":funding_id,"idempotency_key":idempotency_key,
          "proposer_id":proposer_id,"asset_account":asset_account,"customer_account":customer_account,
          "amount_minor":amount_minor,"denomination":denomination,"evidence_type":evidence_type,
          "external_reference":external_reference,"evidence_sha256":evidence_sha256,
          "proposed_at":utc_now(),"operator_key_id":operator_key_id}
        signature=self._sign_funding(operator_private_key_b64,payload)
        self._verify_funding(key["public_key"],payload,signature)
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
              operator_key_id,operator_signature,signing_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,'PENDING_REVIEW',?,?,?)""",
              (funding_id,idempotency_key,proposer_id,asset_account,customer_account,amount_minor,
               denomination,evidence_type,external_reference,evidence_sha256,payload["proposed_at"],
               operator_key_id,signature,"u1r/funding/2"))
        return funding_id

    def approve_funding(self, funding_id: str, auditor_id: str, auditor_key_id: str,
                        auditor_private_key_b64: str) -> dict[str, Any]:
        """Dual-control approval posts internal books; it is not a bank/provider attestation."""
        with self.db:
            item=self.db.execute("SELECT * FROM funding_evidence WHERE funding_id=?",(funding_id,)).fetchone()
            if not item: raise ValueError("funding proposal not found")
            if item["status"] in {"VERIFIED_POSTED", "INTERNAL_REVIEW_APPROVED_POSTED"}:
                return self.funding_receipt(funding_id)
            if item["status"] != "PENDING_REVIEW": raise StateError("funding proposal is not pending review")
            if auditor_id == item["proposer_id"]:
                raise AuthorizationError("funding proposer cannot approve their own evidence")
            key=self._key(auditor_key_id,auditor_id,"AUDITOR")
            approval={"funding_id":funding_id,"auditor_id":auditor_id,"approved_at":utc_now(),
              "evidence_sha256":item["evidence_sha256"],"operator_signature_sha256":hashlib.sha256(item["operator_signature"].encode()).hexdigest()}
            if item["signing_version"] == "u1r/funding/2":
                approval["version"]="u1r/funding/2"
            signature=self._sign_funding(auditor_private_key_b64,approval)
            self._verify_funding(key["public_key"],approval,signature)
            self.db.execute("UPDATE funding_evidence SET approver_id=?,approved_at=?,auditor_key_id=?,auditor_signature=?,status='INTERNAL_REVIEW_APPROVED_POSTED' WHERE funding_id=?",
              (auditor_id,approval["approved_at"],auditor_key_id,signature,funding_id))
            self._append_funding_entry(funding_id,item["asset_account"],"DEBIT",item["amount_minor"],item["denomination"])
            self._append_funding_entry(funding_id,item["customer_account"],"CREDIT",item["amount_minor"],item["denomination"])
        return self.funding_receipt(funding_id)

    def verify_funding_evidence(self) -> dict[str, int]:
        """Re-verify stored operator and auditor signatures against registered public keys."""
        rows=self.db.execute("SELECT * FROM funding_evidence ORDER BY proposed_at,funding_id").fetchall()
        verified=0
        approved=0
        for row in rows:
            if row["signing_version"] not in {"u1r/funding-1","u1r/funding/2"}:
                raise IntegrityError("Unsupported funding signing version")
            operator=self.db.execute("SELECT * FROM keys WHERE key_id=?",(row["operator_key_id"],)).fetchone()
            if not operator or operator["owner_id"] != row["proposer_id"] or operator["role"] != "OPERATOR":
                raise IntegrityError("Funding operator key identity/role mismatch")
            proposal={"version":row["signing_version"],"funding_id":row["funding_id"],
              "idempotency_key":row["idempotency_key"],"proposer_id":row["proposer_id"],
              "asset_account":row["asset_account"],"customer_account":row["customer_account"],
              "amount_minor":row["amount_minor"],"denomination":row["denomination"],
              "evidence_type":row["evidence_type"],"external_reference":row["external_reference"],
              "evidence_sha256":row["evidence_sha256"],"proposed_at":row["proposed_at"],
              "operator_key_id":row["operator_key_id"]}
            self._verify_funding(operator["public_key"],proposal,row["operator_signature"])
            verified += 1
            if row["status"] in {"VERIFIED_POSTED","INTERNAL_REVIEW_APPROVED_POSTED"}:
                if not all([row["approver_id"],row["approved_at"],row["auditor_key_id"],row["auditor_signature"]]):
                    raise IntegrityError("Approved funding record is missing auditor evidence")
                auditor=self.db.execute("SELECT * FROM keys WHERE key_id=?",(row["auditor_key_id"],)).fetchone()
                if (not auditor or auditor["owner_id"] != row["approver_id"]
                    or auditor["role"] != "AUDITOR" or row["approver_id"] == row["proposer_id"]):
                    raise IntegrityError("Funding auditor key identity/role mismatch")
                approval={"funding_id":row["funding_id"],"auditor_id":row["approver_id"],
                  "approved_at":row["approved_at"],"evidence_sha256":row["evidence_sha256"],
                  "operator_signature_sha256":hashlib.sha256(row["operator_signature"].encode()).hexdigest()}
                if row["signing_version"] == "u1r/funding/2":
                    approval["version"]="u1r/funding/2"
                self._verify_funding(auditor["public_key"],approval,row["auditor_signature"])
                approved += 1
            elif row["status"] == "PENDING_REVIEW":
                if any([row["approver_id"],row["approved_at"],row["auditor_key_id"],row["auditor_signature"]]):
                    raise IntegrityError("Pending funding record contains approval metadata")
            else:
                raise IntegrityError("Unknown funding evidence status")
            asset=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(row["asset_account"],)).fetchone()
            customer=self.db.execute("SELECT * FROM accounts WHERE account_id=?",(row["customer_account"],)).fetchone()
            if (not asset or not customer or asset["account_kind"] != "ASSET"
                or customer["account_kind"] != "CUSTOMER"
                or asset["denomination"] != row["denomination"]
                or customer["denomination"] != row["denomination"]):
                raise IntegrityError("Funding account metadata no longer matches signed proposal")
        return {"proposals_verified":verified,"approvals_verified":approved}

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
          "internal_posted":row["status"] in {"VERIFIED_POSTED", "INTERNAL_REVIEW_APPROVED_POSTED"},
          "external_cash_verified":False,
          "note":"Dual approval records an internal evidence-review decision; it does not independently authenticate the underlying provider record or prove cash availability."}

    def receipt(self, instruction_id: str):
        row=self.db.execute("SELECT * FROM instructions WHERE instruction_id=?",(instruction_id,)).fetchone()
        if not row: raise ValueError("instruction not found")
        return {"instruction_id":instruction_id,"status":row['status'],"amount_minor":row['amount_minor'],"denomination":row['denomination'],"payer_id":row['payer_id'],"payee_id":row['payee_id'],"obligor_id":row['obligor_id'],"debit_account":row['debit_account'],"credit_account":row['credit_account'],"settled_at":row['settled_at'],"external_settlement_status":"NOT_INITIATED","external_receipt_verified":False}
