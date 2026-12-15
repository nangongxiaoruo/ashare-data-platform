## 第 10 章 `src/crypto_layer.py`：安全层的八件套

443 行，把课程要求的"完整加密传输、后端安全设计、敏感信息安全存储"落成可运行代码。它不是一个"演示用的假加密"，而是**能经得起追问的实现**：密钥分层、AAD 绑定、审计哈希链、可验证的失败路径。

### 10.1 结构

| 行 | 名字 | 作用 |
|---|---|---|
| 40–86 | `KeyManager` | MK → KEK → DEK 三级密钥 |
| 88–92 | `_restrict` | 文件权限 600 |
| 100–125 | `FieldCipher` | AES-256-GCM 字段级加解密 |
| 128–139 | `mask` | 手机/身份证/邮箱/姓名脱敏 |
| 142–143 | `pseudonymize` | HMAC 假名化 |
| 151–259 | `SecureStore` | SQLite + 全密文字段 |
| 267–322 | `AuditLog` | 审计哈希链 |
| 330–347 | `hash_password` / `verify_password` | PBKDF2 |
| 350–383 | `TokenIssuer` | 教学版 JWT |
| 386–424 | `generate_self_signed_cert` | 自签证书 |
| 427–443 | `rsa_hybrid_demo` | RSA-OAEP + AES-GCM 混合加密演示 |

### 10.2 为什么要"三级密钥"（40–86）

一句话：**主密钥只用来保护密钥，不用来保护数据**。

```
主密钥 MK（32 字节，环境变量或 keys/master.key）
   └─ HKDF-SHA256（salt="bigdata-final-v2", info="kek"）
        └─ KEK（密钥加密密钥，32 字节，只在内存里）
             └─ AES-GCM 加密包裹
                  └─ DEK（数据密钥，32 字节，存在 keys/dek.wrapped 的密文里）
                       └─ 真正加密字段的就是它
```

**好处**：换数据密钥时不用重新加密所有字段（用 KEK 重新包裹 DEK 即可）；主密钥可以放 KMS/DPAPI，而 DEK 可以随数据库走。

**第 53–69 行 `_load_master`**
```python
env = os.environ.get(C.APP_CFG.master_key_env)
if env:
    try:
        raw = base64.urlsafe_b64decode(env + "=" * (-len(env) % 4))
        if len(raw) >= 32:
            return raw[:32]
    except Exception:
        pass
    return hashlib.sha256(env.encode()).digest()
path = self.root / "master.key"
if path.exists():
    return base64.urlsafe_b64decode(path.read_text().strip())
key = secrets.token_bytes(32)
path.write_text(base64.urlsafe_b64encode(key).decode())
_restrict(path)
return key
```
- 优先读环境变量 `BIGDATA_MASTER_KEY`（生产做法：密钥不落盘）
- `"=" * (-len(env) % 4)`：**base64 补齐**。base64 长度必须是 4 的倍数，缺几个补几个等号
- 环境变量不是合法 base64 时，退化为 `sha256(原文)`——**任意字符串都能当主密钥用**，方便老师现场随手输入一个口令
- 都没有才生成并落盘 `keys/master.key`，权限 600

**第 71–85 行 `_load_or_create_dek`**
```python
blob = base64.b64decode(path.read_text().strip())
nonce, ct = blob[:12], blob[12:]
try:
    return AESGCM(self.kek).decrypt(nonce, ct, b"dek")
except InvalidTag:
    raise RuntimeError("DEK 解封失败：主密钥不匹配或文件被篡改") from None
```
`nonce` 12 字节 + 密文（含 16 字节 tag）。解不开说明主密钥换了或文件被改——**这个错误必须显式报出来**，不能静默生成新 DEK，否则原来加密的数据永远解不开了。

`from None`：不显示原始异常链（避免泄露内部细节）。

### 10.3 `FieldCipher`：AAD 是关键（100–125）

```python
def encrypt(self, value, table, row_id, field):
    nonce = os.urandom(12)
    ct = self.aead.encrypt(nonce, str(value).encode(), self._aad(table, row_id, field))
    return base64.b64encode(nonce + ct).decode()
```
**为什么每次都要新的 nonce？** GCM 的 nonce 一旦重复，密钥流就会重复，攻击者可以异或出明文。`os.urandom(12)` 保证每次不同。

**AAD 是什么？** 附加认证数据（Additional Authenticated Data）：**不加密、但参与完整性校验**的数据。这里是 `"table|row_id|field|v1"`。

**它防的是什么攻击？** 假设没有 AAD：

1. 攻击者拿到数据库，把第 1 行的密文（张三的手机号）复制到第 2 行（李四的位置）
2. 解密时 GCM 校验通过（密文本身没被改）
3. 系统显示"李四的手机号是张三的"——数据错位，但没有任何报错

加了 AAD 后，解密第 2 行时传入的 AAD 是 `clients|<李四的id>|phone|v1`，与加密时的不同 → **GCM tag 校验失败，抛 `InvalidTag`**。这称为"密文搬运攻击"防护。

**`flip_byte`（122–125）**：把密文的倒数第 3 字节翻转一位，用于演示"篡改必被检测"。这是给看板"数据安全"页签的 `case=tamper` 用的。

### 10.4 `mask` 与 `pseudonymize`（128–143）

```python
if kind == "phone":
    return v[:3] + "****" + v[-4:] if len(v) >= 7 else "***"
if kind == "id_card":
    return v[:4] + "*" * max(0, len(v) - 8) + v[-4:] if len(v) > 8 else "***"
if kind == "email":
    name, _, domain = v.partition("@")
    return (name[:2] + "***@" + domain) if domain else "***"
if kind == "name":
    return v[0] + "*" * max(1, len(v) - 1) if v else ""
```
- 手机：`138****8000`（前 3 后 4）
- 身份证：`5301**********1234`（前 4 后 4）
- 邮箱：`us***@example.com`（保留域名）
- 姓名：`张*`（只留姓）

`max(0, ...)` / `max(1, ...)`：**防止长度为 0 时产生负数字符串乘法**（`"*" * -3` 在 Python 里是空串，不报错但结果诡异）。

```python
def pseudonymize(value, pepper, salt="client"):
    return "p_" + hmac.new(pepper, f"{salt}|{value}".encode(), hashlib.sha256).hexdigest()[:20]
```
**假名化 vs 加密的区别：**

| | 可逆？ | 用途 |
|---|---|---|
| 加密 | 可逆（有密钥） | 需要还原真实值的场景（客服查单） |
| 假名化 | **不可逆** | 需要"同一个用户在不同表里能关联"，但不需要知道是谁 |

`pepper` 是服务端密钥。没有 pepper 就无法通过"穷举姓名+手机号"反推——**这比裸 HMAC 安全**，因为 HMAC 的密钥若泄露，攻击者可暴力枚举手机号（只有 10^8 种）重建映射。

### 10.5 `SecureStore`：数据库里没有明文（151–259）

**建表（159–171）**
```sql
CREATE TABLE IF NOT EXISTS clients (
    id TEXT PRIMARY KEY,
    name_enc TEXT NOT NULL, phone_enc TEXT NOT NULL,
    id_card_enc TEXT NOT NULL, email_enc TEXT NOT NULL,
    name_pseudo TEXT NOT NULL, created_at TEXT NOT NULL
)
```
**字段名带 `_enc` 后缀**是刻意的：一眼能看出"这列存的是密文"，防止有人直接 `SELECT phone` 而拿到乱码后困惑。

**第 157 行 `check_same_thread=False`**
SQLite 默认禁止跨线程使用同一连接。Web 服务是多线程的（每个请求一个线程），必须关掉这个检查，否则报 `SQLite objects created in a thread can only be used in that same thread`。

代价是**需要自己保证线程安全**——本项目在 `State.db_lock` 里做了串行化。

**`seed`：造 24 条演示数据（181–210）**
```python
surnames = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张"
givens = ["伟", "芳", "娜", ...]
name = surnames[i % len(surnames)] + givens[(i * 3) % len(givens)]
phone = f"1{random_digit(i)}" + "".join(str((i * 7 + j * 3) % 10) for j in range(9))
```
**用确定性公式造数据而不是 `random`**：每次启动生成的 24 条完全一样，看板截图可复现，答辩时两次打开看到的是同一批人。

`id_card` 那行：
```python
f"5301{90 + i % 10:02d}{2000 + i % 20:04d}{10 + i % 12:02d}{10 + i % 20:02d}{1000 + i:04d}"
```
拼的是"云南(5301) + 区县码 + 出生年 + 月 + 日 + 顺序码"，既像真身份证又保证合法长度（18 位）。

`if cur.fetchone()[0] > 0: return 0`：**幂等**，已有数据就不重复插。

**`masked_page`（212–229）**
```python
"name": mask(self.cipher.decrypt(r["name_enc"], "clients", r["id"], "name"), "name"),
```
注意这里**先解密再脱敏**。为什么不直接存脱敏值？因为 admin 需要看原文（`raw` 方法），而 analyst 只看脱敏——**同一份数据，按角色决定展示到哪一层**。

**`raw`（231–241）**：只有 admin 能调到（服务器在 `_auth` 里控制）。

### 10.6 `AuditLog`：哈希链（267–322）

**核心思想**：每条日志记录**上一条的哈希**，形成链条。改任何一条，它后面所有记录的哈希都对不上。

```python
digest = hashlib.sha256(
    (prev + json.dumps(event, ensure_ascii=False, sort_keys=True)).encode()
).hexdigest()
```
- `prev`：上一条的哈希（第一条用 64 个 0）
- `sort_keys=True`：**字段顺序固定**，否则同样的内容可能序列化出不同字符串，哈希不稳定
- `ensure_ascii=False`：中文按 UTF-8 编码，保证跨平台一致

**`_last_hash` 的读文件技巧（272–279）**
```python
fh.seek(0, os.SEEK_END)
fh.seek(max(0, fh.tell() - 4096))
lines = fh.read().decode("utf-8", "ignore").strip().splitlines()
return json.loads(lines[-1])["hash"] if lines else "0" * 64
```
**只读文件最后 4KB**，而不是整个文件。日志可能有几十万行，每次追加都全量读取会越来越慢（O(n²)）。这是"日志型数据结构"的标准优化。

`"ignore"` 在这里可以接受：读 4KB 起点可能落在某行中间，第一行是残缺的，反正只取最后一行。

**`verify`（307–322）**
```python
ev = json.loads(line)
stored = ev.pop("hash")      # 取出并删除 hash 字段
expect = hashlib.sha256((prev + json.dumps(ev, sort_keys=True)).encode()).hexdigest()
if stored != expect or ev.get("prev") != prev:
    return False, count
prev = stored
```
**必须 `pop` 掉 `hash` 字段再算**，因为计算时它还不存在。`ev.get("prev") != prev` 是第二重校验：防止有人把**整条记录**（含 hash）搬到别的位置。

返回 `(是否完整, 校验到第几条)`——如果被篡改，能精确定位到哪一条。

### 10.7 口令：自描述哈希串（330–347）

```python
return base64.b64encode(salt).decode(), f"pbkdf2_sha256${iterations}${base64.b64encode(dk).decode()}"
```
**为什么把迭代次数写进哈希串？** 因为将来想提高迭代次数（200,000 → 600,000）时，老用户的密码还得能验证。如果写死 `200000`，改了参数所有老口令全部失效。

```python
algo, iters, digest = hash_b64.split("$")
if algo != "pbkdf2_sha256": return False
expect = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iters))
return hmac.compare_digest(base64.b64encode(expect).decode(), digest)
```
`hmac.compare_digest` 而不是 `==`：**防时序攻击**。`==` 会在第一个不同字符处提前返回，攻击者可以通过测量响应时间逐字符猜出哈希。

**为什么用 PBKDF2 而不是直接 sha256？** PBKDF2 故意慢（200,000 次迭代 ≈ 0.1 秒），让暴力破解从"每秒十亿次"降到"每秒十次"。

### 10.8 `TokenIssuer`：教学版 JWT（358–383）

```python
payload = {"sub": username, "role": role, "exp": exp, "jti": uuid.uuid4().hex[:12]}
body = b64url(json.dumps(payload, separators=(",", ":")).encode())
sig = b64url(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
return f"eyJhbGciOiJIUzI1NiJ9.{body}.{sig}", exp
```
标准 JWT 三段式：`header.payload.signature`，用 `.` 连接。

- `header` 固定为 `{"alg":"HS256","typ":"JWT"}` 的 base64（就是那个 `eyJhbGciOiJIUzI1NiJ9`）
- `payload` 里 `exp` 过期时间、`jti` 唯一 id（防重放）
- `sig` 是对 `body` 的 HMAC 签名

**为什么不用 pyjwt？** 同样是为了零依赖，而且 40 行就能讲清楚。

**验证（372–383）**
```python
if not hmac.compare_digest(sig, expect): return None
if payload.get("exp", 0) < time.time(): return None
```
**先验签再读内容**——顺序很重要：如果先解析 payload 再看签名，攻击者可以构造恶意 payload 让解析器崩溃（虽然 JSON 解析器很健壮，但这是原则问题）。

`except Exception: return None`：任何格式错误（少一段、base64 非法）都视为无效令牌，**不区分具体原因**（避免给攻击者信息）。

### 10.9 自签证书（386–424）

```python
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
san = x509.SubjectAlternativeName([
    x509.DNSName("localhost"),
    x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1")),
])
```
- RSA 2048：够用且生成快（4096 要几秒，演示时卡顿明显）
- **必须带 SAN**：现代浏览器（Chrome 58+）不再看 CN 字段，没有 SAN 会报 `NET::ERR_CERT_COMMON_NAME_INVALID`
- SAN 里同时写 `localhost` 和 `127.0.0.1`：用户用哪个访问都能过

`if cert_path.exists() and key_path.exists(): return`：**证书复用**。每次启动都生成新证书，浏览器会不断弹"证书已变更"，体验极差。

### 10.10 `rsa_hybrid_demo`：为什么真实系统要"混合加密"（427–443）

```python
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
session = AESGCM.generate_key(bit_length=256)
ct = AESGCM(session).encrypt(nonce, message.encode(), b"transport")
wrapped = key.public_key().encrypt(session, padding.OAEP(...))
```
**RSA 只能加密很短的数据**（2048 位密钥最多加密约 190 字节），而业务报文可能几 MB。所以：

1. 随机生成一个 **AES 会话密钥**（快、能加密任意长度）
2. 用 RSA **只加密这个会话密钥**（190 字节以内，没问题）
3. 接收方用 RSA 私钥解出会话密钥，再用它解报文

这就是 TLS 本身的工作方式（TLS 1.3 里换成 ECDHE，原理相同）。这个演示的价值在于：**能让老师看到"传输层加密"不是一句口号**，而是"公钥包裹会话密钥 + 对称加密报文"的具体实现。

`padding.OAEP(..., label=None)`：**必须用 OAEP**，不能用 `PKCS1v15`（后者有 Bleichenbacher 攻击），这是密码学常识性坑。

### 10.11 新手坑

1. **AES-GCM 复用 nonce** → 密钥流重复，等于明文
2. **不写 AAD** → 密文可被搬运到别的行/字段
3. **用 `==` 比较哈希** → 时序攻击
4. **明文存 DEK** → 数据库被拖走就全完了
5. **`keys/` 目录提交到 git** → 本项目用 `.gitignore` 排除，但很多人忘
6. **PBKDF2 迭代次数写死** → 换参数后老口令全废
