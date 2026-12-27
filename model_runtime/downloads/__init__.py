"""Fetches AI models from huggingface.co. The only part of this system that reaches the internet.

``python3 -m model_runtime.downloads`` is started by a socket unit when a person has allowed it, and ends by itself. The
firewall lets it out for just as long as it runs (os/llm/rootfs/etc/systemd/system/pai-download.service). It has an
account of its own that can read and change nothing but its two folders (docs/architecture/LOCAL_AI_DESIGN.md).
"""
