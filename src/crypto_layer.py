"""安全层：字段级加密、密钥分层、假名化、审计链、口令与令牌。

设计取舍（报告"安全性分析"一节可直接展开）：
- 传输：app/server.py 起 HTTPS（自签证书），登录口令与业务数据都不走明文 HTTP；
- 存储：敏感字段 AES-256-GCM 逐字段加密，AAD 绑定 (表, 行, 字段)，防止密文被"搬运"到别的行；
- 密钥：主密钥(MK) → HKDF → 密钥加密密钥(KEK) → 包裹数据密钥(DEK)，DEK 不落盘明文；
- 完整性：GCM tag + 审计日志哈希链，任何一行被改动都能定位；
- 最小化：展示层只给掩码值，假名化字段不可逆（HMAC + 服务端 pepper）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import NameOID

from . import config as C

# --------------------------------------------------------------------------- #
# 密钥管理：MK -> KEK -> DEK
# --------------------------------------------------------------------------- #


class KeyManager:
    def __init__(self, root: Path = C.KEYS) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.mk = self._load_master()
        self.kek = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"bigdata-final-v2",
            info=b"kek",
        ).derive(self.mk)
        self.dek = self._load_or_create_dek()

    def _load_master(self) -> bytes:
        env = os.environ.get(C.APP_CFG.master_key_env)
        if env:
            try:
                raw = base64.urlsafe_b64decode(env + "=" * (-len(env) % 4))
                if len(raw) >= 32:
                    return raw[:32]
            except Exception:  # noqa: BLE001
                pass
            return hashlib.sha256(env.encode()).digest()
        path = self.root / "master.key"
        if path.exists():
            return base64.urlsafe_b64decode(path.read_text().strip())
        key = secrets.token_bytes(32)
        path.write_text(base64.urlsafe_b64encode(key).decode())
        _restrict(path)
        return key

    def _load_or_create_dek(self) -> bytes:
        path = self.root / "dek.wrapped"
        if path.exists():
            blob = base64.b64decode(path.read_text().strip())
            nonce, ct = blob[:12], blob[12:]
            try:
                return AESGCM(self.kek).decrypt(nonce, ct, b"dek")
            except InvalidTag:
                raise RuntimeError("DEK 解封失败：主密钥不匹配或文件被篡改") from None
        dek = secrets.token_bytes(32)
        nonce = os.urandom(12)
        ct = AESGCM(self.kek).encrypt(nonce, dek, b"dek")
        path.write_text(base64.b64encode(nonce + ct).decode())
        _restrict(path)
        return dek


def _restrict(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# 字段级加密
# --------------------------------------------------------------------------- #


@dataclass
class FieldCipher:
    dek: bytes
    version: str = "v1"

    def __post_init__(self) -> None:
        self.aead = AESGCM(self.dek)

    @staticmethod
    def _aad(table: str, row_id: str, field: str) -> bytes:
        return f"{table}|{row_id}|{field}|v1".encode()

    def encrypt(self, value: str, table: str, row_id: str, field: str) -> str:
        nonce = os.urandom(12)
        ct = self.aead.encrypt(nonce, str(value).encode(), self._aad(table, row_id, field))
        return base64.b64encode(nonce + ct).decode()

    def decrypt(self, token: str, table: str, row_id: str, field: str) -> str:
        blob = base64.b64decode(token)
        return self.aead.decrypt(blob[:12], blob[12:], self._aad(table, row_id, field)).decode()

    @staticmethod
    def flip_byte(token: str, pos: int = -3) -> str:
        blob = bytearray(base64.b64decode(token))
        blob[pos] ^= 0x01
        return base64.b64encode(bytes(blob)).decode()


def mask(value: str, kind: str) -> str:
    v = str(value)
    if kind == "phone":
        return v[:3] + "****" + v[-4:] if len(v) >= 7 else "***"
    if kind == "id_card":
        return v[:4] + "*" * max(0, len(v) - 8) + v[-4:] if len(v) > 8 else "***"
    if kind == "email":
        name, _, domain = v.partition("@")
        return (name[:2] + "***@" + domain) if domain else "***"
    if kind == "name":
        return v[0] + "*" * max(1, len(v) - 1) if v else ""
    return "***"


def pseudonymize(value: str, pepper: bytes, salt: str = "client") -> str:
    return "p_" + hmac.new(pepper, f"{salt}|{value}".encode(), hashlib.sha256).hexdigest()[:20]


# --------------------------------------------------------------------------- #
# 敏感数据存储（SQLite + 字段级密文）
# --------------------------------------------------------------------------- #


class SecureStore:
    def __init__(self, db_path: Path, cipher: FieldCipher, pepper: bytes) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cipher = cipher
        self.pepper = pepper
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients (
                id TEXT PRIMARY KEY,
                name_enc TEXT NOT NULL,
                phone_enc TEXT NOT NULL,
                id_card_enc TEXT NOT NULL,
                email_enc TEXT NOT NULL,
                name_pseudo TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def close(self) -> None:
        """显式关闭连接，便于测试与优雅退出（Windows 下未关闭会锁住 db 文件）。"""
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def seed(self, n: int = 24) -> int:
        cur = self.conn.execute("SELECT COUNT(*) FROM clients")
        if cur.fetchone()[0] > 0:
            return 0
        surnames = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张"
        givens = ["伟", "芳", "娜", "敏", "静", "磊", "洋", "勇", "艳", "杰", "涛", "明", "超", "秀英", "霞", "平"]
        rows = []
        for i in range(n):
            rid = uuid.uuid4().hex[:12]
            name = surnames[i % len(surnames)] + givens[(i * 3) % len(givens)]
            phone = f"1{random_digit(i)}" + "".join(str((i * 7 + j * 3) % 10) for j in range(9))
            id_card = f"5301{90 + i % 10:02d}{2000 + i % 20:04d}{10 + i % 12:02d}{10 + i % 20:02d}{1000 + i:04d}"
            email = f"user{i:03d}@example.com"
            rows.append(
                (
                    rid,
                    self.cipher.encrypt(name, "clients", rid, "name"),
                    self.cipher.encrypt(phone, "clients", rid, "phone"),
                    self.cipher.encrypt(id_card, "clients", rid, "id_card"),
                    self.cipher.encrypt(email, "clients", rid, "email"),
                    pseudonymize(name + phone, self.pepper),
                    datetime.now().isoformat(timespec="seconds"),
                )
            )
        self.conn.executemany(
            "INSERT INTO clients VALUES (?,?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def masked_page(self, limit: int = 10, offset: int = 0) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM clients ORDER BY created_at LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "name": mask(self.cipher.decrypt(r["name_enc"], "clients", r["id"], "name"), "name"),
                    "phone": mask(self.cipher.decrypt(r["phone_enc"], "clients", r["id"], "phone"), "phone"),
                    "id_card": mask(self.cipher.decrypt(r["id_card_enc"], "clients", r["id"], "id_card"), "id_card"),
                    "email": mask(self.cipher.decrypt(r["email_enc"], "clients", r["id"], "email"), "email"),
                    "pseudo": r["name_pseudo"],
                    "created_at": r["created_at"],
                }
            )
        return out

    def raw(self, row_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM clients WHERE id=?", (row_id,)).fetchone()
        if not r:
            return None
        return {
            "id": r["id"],
            "name": self.cipher.decrypt(r["name_enc"], "clients", r["id"], "name"),
            "phone": self.cipher.decrypt(r["phone_enc"], "clients", r["id"], "phone"),
            "id_card": self.cipher.decrypt(r["id_card_enc"], "clients", r["id"], "id_card"),
            "email": self.cipher.decrypt(r["email_enc"], "clients", r["id"], "email"),
        }

    def ciphertext_sample(self) -> dict | None:
        r = self.conn.execute("SELECT * FROM clients ORDER BY created_at LIMIT 1").fetchone()
        if not r:
            return None
        return {
            "id": r["id"],
            "phone_enc": r["phone_enc"],
            "phone_masked": mask(self.cipher.decrypt(r["phone_enc"], "clients", r["id"], "phone"), "phone"),
        }

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]


def random_digit(seed: int) -> str:
    # 只用于造演示数据，不用于真实随机数
    return str((seed * 3 + 5) % 10)


# --------------------------------------------------------------------------- #
# 审计日志哈希链
# --------------------------------------------------------------------------- #


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _last_hash(self) -> str:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return "0" * 64
        with open(self.path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 4096))
            lines = fh.read().decode("utf-8", "ignore").strip().splitlines()
        return json.loads(lines[-1])["hash"] if lines else "0" * 64

    def append(self, actor: str, role: str, ip: str, action: str, ok: bool, detail: str = "") -> dict:
        prev = self._last_hash()
        event = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "actor": actor,
            "role": role,
            "ip": ip,
            "action": action,
            "ok": ok,
            "detail": detail,
            "prev": prev,
        }
        digest = hashlib.sha256(
            (prev + json.dumps(event, ensure_ascii=False, sort_keys=True)).encode()
        ).hexdigest()
        event["hash"] = digest
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def tail(self, n: int = 12) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").strip().splitlines()[-n:]
        return [json.loads(x) for x in lines]

    def verify(self) -> tuple[bool, int]:
        if not self.path.exists():
            return True, 0
        prev = "0" * 64
        count = 0
        for line in self.path.read_text(encoding="utf-8").strip().splitlines():
            ev = json.loads(line)
            stored = ev.pop("hash")
            expect = hashlib.sha256(
                (prev + json.dumps(ev, ensure_ascii=False, sort_keys=True)).encode()
            ).hexdigest()
            if stored != expect or ev.get("prev") != prev:
                return False, count
            prev = stored
            count += 1
        return True, count


# --------------------------------------------------------------------------- #
# 口令、令牌、证书
# --------------------------------------------------------------------------- #


def hash_password(password: str, salt: bytes | None = None, iterations: int = 200_000) -> tuple[str, str]:
    """返回 (salt_b64, 自描述哈希串)。哈希串格式：pbkdf2_sha256$迭代次数$digest_b64，
    把参数写进哈希本身，日后调整迭代次数或算法时旧口令仍然可验证。"""
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return base64.b64encode(salt).decode(), f"pbkdf2_sha256${iterations}${base64.b64encode(dk).decode()}"


def verify_password(password: str, salt_b64: str, hash_b64: str) -> bool:
    try:
        algo, iters, digest = hash_b64.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expect = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(base64.b64encode(expect).decode(), digest)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class TokenIssuer:
    """教学版 JWT：header 固定，payload 带 sub/role/exp/jti，HMAC-SHA256 签名。"""

    def __init__(self, secret: bytes, ttl: int = 3600) -> None:
        self.secret = secret
        self.ttl = ttl

    def issue(self, username: str, role: str) -> tuple[str, int]:
        exp = int(time.time()) + self.ttl
        payload = {"sub": username, "role": role, "exp": exp, "jti": uuid.uuid4().hex[:12]}
        body = b64url(json.dumps(payload, separators=(",", ":")).encode())
        sig = b64url(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"eyJhbGciOiJIUzI1NiJ9.{body}.{sig}", exp

    def verify(self, token: str) -> dict | None:
        try:
            header, body, sig = token.split(".")
            expect = b64url(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, expect):
                return None
            payload = json.loads(unb64url(body))
            if payload.get("exp", 0) < time.time():
                return None
            return payload
        except Exception:  # noqa: BLE001
            return None


def generate_self_signed_cert(cert_dir: Path) -> tuple[Path, Path]:
    cert_dir = Path(cert_dir)
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = cert_dir / "server.crt", cert_dir / "server.key"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "CN"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "YNU BigData Final"),
            x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
        ]
    )
    san = x509.SubjectAlternativeName(
        [x509.DNSName("localhost"), x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1"))]
    )
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    _restrict(key_path)
    return cert_path, key_path


def rsa_hybrid_demo(message: str) -> dict:
    """演示"传输加密"：RSA-OAEP 包裹一次性 AES 密钥，AES-GCM 加密报文。"""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    session = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ct = AESGCM(session).encrypt(nonce, message.encode(), b"transport")
    wrapped = key.public_key().encrypt(
        session,
        padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    return {
        "ciphertext": base64.b64encode(ct).decode(),
        "wrapped_key": base64.b64encode(wrapped).decode(),
        "nonce": base64.b64encode(nonce).decode(),
        "bytes": len(ct) + len(wrapped),
        "note": "RSA-2048-OAEP 包裹 AES-256-GCM 会话密钥；私钥不出服务端",
    }
