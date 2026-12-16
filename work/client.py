# -*- coding: utf-8 -*-
"""院校实习平台接口客户端：会话、签名、AES 加密与登录。"""

import base64
import hashlib
import json
import random
import time

import requests
from Cryptodome.Cipher import AES
from Cryptodome.Util.Padding import pad, unpad

BASE_URL = "https://dgsx.hubstc.edu.cn"
APP_VERSION = "v1.0"
TIMEOUT = 20
WEB_PATH = "/web/"

LOGIN_PATH = "/api/common/auth/login"
USER_INFO_PATH = "/api/portal/user/get-info"
PLAN_LIST_PATH = "/api/portal/practice-plan-student/get-plan-list"
ADD_REPORT_PATH = "/api/portal/practice-student-report/add"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
    "Gecko/20100101 Firefox/162.0"
)


class SiteError(Exception):
    """接口返回码非 0、解密失败或网络异常。"""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def request_stamp():
    """毫秒时间戳，附加随机抖动（与服务端校验规则一致）。"""
    return str(int(time.time() * 1000) + random.randint(1, 1000))


def request_sign(stamp):
    inner = hashlib.md5(stamp.encode("utf-8")).hexdigest()
    return hashlib.md5((inner + APP_VERSION).encode("utf-8")).hexdigest()


def _urlsafe_b64(text):
    return text.replace("/", "_").replace("+", "-").rstrip("=")


def _restore_b64(text):
    text = text.replace("_", "/").replace("-", "+")
    missing = len(text) % 4
    return text + "=" * (4 - missing) if missing else text


def encrypt_payload(data, sign):
    """以请求签名为密钥做 AES-ECB 加密，返回 urlsafe base64。"""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    cipher = AES.new(sign.encode("utf-8"), AES.MODE_ECB)
    return _urlsafe_b64(base64.b64encode(cipher.encrypt(pad(raw, AES.block_size))).decode("ascii"))


def decrypt_payload(text, key):
    cipher = AES.new(key.encode("utf-8"), AES.MODE_ECB)
    raw = unpad(cipher.decrypt(base64.b64decode(_restore_b64(text))), AES.block_size)
    return json.loads(raw.decode("utf-8"))


class SiteClient:
    """一个学生账号对应一个实例。"""

    def __init__(self, account, password):
        self.account = str(account).strip()
        self.password = str(password)
        self.token = None
        self.session = requests.Session()
        # 学校平台在校园内网（本机解析到 10.x 地址），不能被系统代理接管：
        # requests 默认 trust_env=True，会读取 Windows 注册表里的代理（如 Clash 的
        # 127.0.0.1:7890），把请求丢给外网节点。结果是 TCP 连上了却一直读不到响应，
        # 20 秒后报 “Read timed out”。这里强制直连平台，忽略系统代理与 .netrc。
        self.session.trust_env = False
        self.session.proxies = {}
        self.session.headers.update({"User-Agent": USER_AGENT})

    # ---------------- 底层请求 ----------------
    def _headers(self, stamp, sign):
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "app-version": APP_VERSION,
            "request-time": stamp,
            "request-sign": sign,
            "fromtype": "4",
            "schoolid": "1",
            "identifier": "1",
            "Referer": BASE_URL + WEB_PATH,
            "Origin": BASE_URL,
        }
        if self.token:
            headers["Authorization"] = "Bearer %s" % self.token
        return headers

    @staticmethod
    def _parse(response):
        try:
            body = response.json()
        except ValueError:
            raise SiteError("接口返回非 JSON 数据（HTTP %s）" % response.status_code)
        code = body.get("code")
        if code not in (0, "0"):
            raise SiteError(body.get("message") or "接口请求失败", code=code)
        return body

    def _request(self, method, path, data=None, params=None):
        stamp = request_stamp()
        sign = request_sign(stamp)
        headers = self._headers(stamp, sign)
        try:
            if method == "GET":
                response = self.session.get(
                    BASE_URL + path, headers=headers, params=params, timeout=TIMEOUT
                )
            else:
                payload = {"encryption_param": encrypt_payload(data or {}, sign)}
                response = self.session.post(
                    BASE_URL + path, headers=headers, json=payload, timeout=TIMEOUT
                )
        except requests.RequestException as exc:
            raise SiteError("网络请求失败：%s" % exc)
        return self._parse(response)

    # ---------------- 业务接口 ----------------
    def login(self):
        """先取 PHPSESSID，再加密提交账号密码，返回 access_token。"""
        try:
            self.session.get(BASE_URL + WEB_PATH, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise SiteError("无法访问实习平台：%s" % exc)

        body = self._request(
            "POST", LOGIN_PATH, {"mobile": self.account, "password": self.password}
        )
        data = body.get("data")
        if isinstance(data, str):
            key = hashlib.md5(str(body.get("sn")).encode("utf-8")).hexdigest()
            try:
                data = decrypt_payload(data, key)
            except Exception as exc:
                raise SiteError("登录数据解密失败：%s" % exc)
        data = data or {}
        token = data.get("access_token") or data.get("token")
        if not token:
            raise SiteError("登录成功但未取得访问令牌")
        self.token = token
        return token

    def get_json(self, path, params=None):
        return self._request("GET", path, params=params).get("data")

    def post_json(self, path, data):
        return self._request("POST", path, data)

    def user_info(self):
        return self.get_json(USER_INFO_PATH) or {}

    def plans(self):
        data = self.get_json(PLAN_LIST_PATH) or {}
        return data.get("data") or []
