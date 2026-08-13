"""Securely save one provider API key without echoing it to the console."""

from __future__ import annotations

import argparse
import getpass

from app.api.provider_catalog import PROVIDER_BY_ID, provider_template
from app.security.credential_store import get_api_key, masked_key, set_api_key


def main() -> int:
    parser = argparse.ArgumentParser(description="安全保存 MultiProvider API Key")
    parser.add_argument("provider", nargs="?", default="deepseek", choices=tuple(PROVIDER_BY_ID))
    args = parser.parse_args()
    provider_id = args.provider
    label = provider_template(provider_id).label
    print(f"DeepSeek Companion MultiProvider - 安全保存 {label} API Key")
    print("输入内容不会显示，也不会写入命令历史。按 Ctrl+C 可取消。")
    key = getpass.getpass(f"请输入 {label} API Key：").strip()
    if not key:
        print("未输入任何内容，已取消。")
        return 1
    set_api_key(key, provider_id)
    del key
    if not get_api_key(provider_id):
        print("保存失败：Windows Credential Manager 未返回凭据。")
        return 2
    print(f"保存成功（Windows 凭据管理器或 DPAPI 加密文件）：{masked_key(provider_id)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
