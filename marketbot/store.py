"""봇이 기억해야 하는 것(보낸 날짜, 추천 목록, 시장 판단)을 파일 하나에 저장한다."""
from __future__ import annotations

import json
import os
import time


class Store:
    def __init__(self, folder, readonly=False):
        self.folder = folder
        self.path = os.path.join(folder, "state.json")
        self.readonly = readonly
        self.data = self._read()

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except ValueError:
            # 저장하다 전원이 꺼진 경우 등. 망가진 파일은 옆에 남겨 두고 새로 시작한다
            if not self.readonly:
                os.replace(self.path, self.path + ".broken-%d" % int(time.time()))
            return {}

    def get(self, *keys, default=None):
        node = self.data
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node

    def put(self, value, *keys):
        node = self.data
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = value

    def save(self):
        if self.readonly:
            return
        os.makedirs(self.folder, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
