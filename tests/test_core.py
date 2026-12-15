"""核心逻辑单元测试（stdlib unittest，不依赖 pytest）。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from src.crypto_layer import (
    AuditLog,
    FieldCipher,
    KeyManager,
    SecureStore,
    TokenIssuer,
    hash_password,
    mask,
    pseudonymize,
    verify_password,
)
from src.model import auc_score, fit_logistic, sigmoid
from src.preprocess import rsi


class TestCrypto(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        km = KeyManager(self.root / "keys")
        self.cipher = FieldCipher(km.dek)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_roundtrip(self) -> None:
        token = self.cipher.encrypt("13800138000", "clients", "r1", "phone")
        self.assertNotIn("13800138000", token)
        self.assertEqual(self.cipher.decrypt(token, "clients", "r1", "phone"), "13800138000")

    def test_tamper_detected(self) -> None:
        token = self.cipher.encrypt("13800138000", "clients", "r1", "phone")
        bad = FieldCipher.flip_byte(token)
        with self.assertRaises(Exception):
            self.cipher.decrypt(bad, "clients", "r1", "phone")

    def test_aad_binding(self) -> None:
        """密文搬到另一行/另一字段必须解密失败，防止密文替换攻击。"""
        token = self.cipher.encrypt("13800138000", "clients", "r1", "phone")
        with self.assertRaises(Exception):
            self.cipher.decrypt(token, "clients", "r2", "phone")
        with self.assertRaises(Exception):
            self.cipher.decrypt(token, "clients", "r1", "email")

    def test_password_and_token(self) -> None:
        salt, digest = hash_password("Admin@2026", iterations=1000)
        self.assertTrue(verify_password("Admin@2026", salt, digest))
        self.assertFalse(verify_password("wrong", salt, digest))
        issuer = TokenIssuer(b"x" * 32, ttl=60)
        token, _ = issuer.issue("admin", "admin")
        self.assertEqual(issuer.verify(token)["role"], "admin")
        self.assertIsNone(issuer.verify(token[:-2] + "aa"))

    def test_mask(self) -> None:
        self.assertEqual(mask("13800138000", "phone"), "138****8000")
        self.assertEqual(mask("a@b.com", "email"), "a***@b.com")

    def test_audit_chain(self) -> None:
        log = AuditLog(self.root / "audit.jsonl")
        log.append("admin", "admin", "127.0.0.1", "LOGIN", True)
        log.append("admin", "admin", "127.0.0.1", "READ", True)
        ok, n = log.verify()
        self.assertTrue(ok)
        self.assertEqual(n, 2)
        # 篡改中间一条，链校验必须失败
        lines = (self.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        ev = json.loads(lines[0])
        ev["ok"] = False
        lines[0] = json.dumps(ev, ensure_ascii=False)
        (self.root / "audit.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok2, _ = log.verify()
        self.assertFalse(ok2)

    def test_secure_store(self) -> None:
        store = SecureStore(self.root / "c.db", self.cipher, b"pepper")
        try:
            self.assertEqual(store.seed(4), 4)
            rows = store.masked_page()
            self.assertEqual(len(rows), 4)
            self.assertIn("*", rows[0]["phone"])
            self.assertTrue(store.ciphertext_sample()["phone_enc"])
            self.assertEqual(pseudonymize("a", b"p"), pseudonymize("a", b"p"))
        finally:
            store.close()


class TestQuant(unittest.TestCase):
    def test_auc_perfect(self) -> None:
        y = np.array([0, 0, 1, 1])
        p = np.array([0.1, 0.2, 0.8, 0.9])
        self.assertAlmostEqual(auc_score(y, p), 1.0)

    def test_auc_reverse(self) -> None:
        y = np.array([0, 0, 1, 1])
        p = np.array([0.9, 0.8, 0.2, 0.1])
        self.assertAlmostEqual(auc_score(y, p), 0.0)

    def test_logistic_separable(self) -> None:
        rng = np.random.default_rng(0)
        X = rng.normal(size=(400, 2))
        y = (X[:, 0] + X[:, 1] > 0).astype(int)
        w = fit_logistic(X, y, l2=1e-3, lr=0.05, epochs=300)
        acc = ((sigmoid(np.c_[np.ones(len(X)), X] @ w) >= 0.5) == y).mean()
        self.assertGreater(acc, 0.9)

    def test_rsi_bounds(self) -> None:
        rng = np.random.default_rng(1)
        close = pd.Series(100 + np.cumsum(rng.normal(size=200)))
        r = rsi(close, 14).dropna()
        self.assertTrue(((r >= 0) & (r <= 100)).all())

    def test_label_is_forward(self) -> None:
        """标签必须来自未来：最后一天没有 fwd1，且 fwd1[t] = close[t+1]/close[t]-1。"""
        close = pd.Series([10.0, 11.0, 12.0])
        fwd = close.shift(-1) / close - 1
        self.assertAlmostEqual(fwd.iloc[0], 0.1)
        self.assertTrue(np.isnan(fwd.iloc[-1]))


if __name__ == "__main__":
    unittest.main()
