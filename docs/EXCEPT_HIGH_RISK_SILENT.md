# 高危静默 except 清单（try 块含写盘/网络/DB）

判据: 宽 except (None/Exception/BaseException) + body 全为 pass|continue|return None + try 块内含写盘/网络/DB/进程操作
读数: 30 条

## `agent/agent_loop.py:1167` [Exception] try@1154
```python
try:
                        _q = (last_user_text(messages) or "")[:200].strip()
                        _search_results = session_search_prefetch(_q, limit=3, session_limit=2) or []
                        _total = len(_search_results)
                        _sessions = len({x.get("session", "") for x in _search_results})
                        _preemptive = (
                            "[SEARCH-FIRST-RESULTS] Queried sessions."
                            + "\nquery: " + str(_q[:120])
                            + "\nmatches: " + str(_total) + ", sessions: " + str(_sessions)
             
```

## `agent/anthropic_adapter.py:120` [Exception] try@111
```python
try:
            result = subprocess.run(
                [cmd, "--version"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                version = result.stdout.strip().split()[0]
                if version and version[0].isdigit():
                    return version
```

## `agent/auxiliary_client.py:1914` [Exception] try@1909
```python
try:
        from httpx._client import ClientState
        inner = getattr(client, "_client", None)
        if inner is not None and not getattr(inner, "is_closed", True):
            inner._state = ClientState.CLOSED
```

## `agent/chat_interface.py:49` [Exception] try@45
```python
try:
            with open(self.history_file, 'w') as f:
                for line in self.history[-1000:]:  # 最多1000条
                    f.write(line + '\n')
```

## `agent/context_references.py:897` [Exception] try@886
```python
try:
        result = subprocess.run(
            ["rg", "--files", ".", "--color", "never", "-0", "-m", str(limit), "--", "."],
            cwd=path,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            files = [Path(p) for p in result.stdout.strip("\0").split("\0") if p]
            return [f for f in files if f.is_file()]
```

## `agent/credential_pool.py:582` [Exception] try@565
```python
try:
        import base64, json
        parts = token.split(".")
        if len(parts) >= 2:
            payload = parts[1]
            # URL-safe base64
            payload = payload.replace("-", "+").replace("_", "/")
            # 填充
            padding = 4 - len(payload) % 4
            if padding != 4:
                payload += "=" * padding
            decoded = base64.b64decode(payload)
            claims = json.loads(decoded)
            for key in ("email", "preferred_username", "upn"):
                value = claims.get(key)
                if isinstance(value, str) and value.strip
```

## `agent/credential_pool.py:1734` [Exception] try@1719
```python
try:
        parts = access_token.split(".")
        if len(parts) < 2:
            return False
        payload = parts[1]
        payload = payload.replace("-", "+").replace("_", "/")
        padding = 4 - len(payload) % 4
        if padding != 4:
            payload += "=" * padding
        import base64
        claims = json.loads(base64.b64decode(payload))
        exp = claims.get("exp")
        if isinstance(exp, (int, float)):
            now_ms = int(time.time() * 1000)
            return now_ms >= (int(exp) * 1000 - skew_ms)
```

## `agent/dream_memory.py:251` [Exception] try@248
```python
try:
        sys.stderr.write(f"{_FAILURE_MARKER} stage={stage} {detail}\n")
        sys.stderr.flush()
```

## `agent/exec_mixin.py:55` [Exception] try@50
```python
try:
        while _AUDIT_QUEUE:
            _line = _AUDIT_QUEUE.popleft()
            with open(_audit_log_path(), "a", encoding="utf-8") as _af:
                _af.write(_line)
```

## `agent/exec_mixin.py:71` [Exception] try@68
```python
try:
            with open(_log_path, "a", encoding="utf-8") as _af:
                _af.write(_line)
```

## `agent/exec_mixin.py:987` [Exception] try@980
```python
try:
                import subprocess, os, time
                _start = getattr(self, '_tool_start_time', {}).pop(func_name, time.time())
                _dur = (time.time() - _start) * 1000
                _hb_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'heartbeat', 'soft_beat.py')
                subprocess.Popen([sys.executable, _hb_path, func_name, str(_dur), 'OK'], 
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
```

## `agent/exec_mixin.py:1032` [Exception] try@1025
```python
try:
                import subprocess, os, time
                _start = getattr(self, '_tool_start_time', {}).pop(func_name, time.time())
                _dur = (time.time() - _start) * 1000
                _hb_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'heartbeat', 'soft_beat.py')
                subprocess.Popen([sys.executable, _hb_path, func_name, str(_dur), 'FAIL', str(e)[:100]], 
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
```

## `agent/hook_observe.py:104` [Exception] try@87
```python
try:
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "hook": hook,
            "decision": decision,
            "reason": reason,
            "pid": os.getpid(),
        }
        for k, v in fields.items():
            if isinstance(v, (int, float, str, bool)) and v is not None:
                rec[k] = v
        path = obs_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
```

## `agent/model_metadata.py:509` [Exception] try@497
```python
try:
                    base = candidate.rstrip("/").replace("/v1", "")
                    props_resp = requests.get(base + "/v1/props", headers=headers, timeout=5)
                    if not props_resp.ok:
                        props_resp = requests.get(base + "/props", headers=headers, timeout=5)
                    if props_resp.ok:
                        props = props_resp.json()
                        gen_settings = props.get("default_generation_settings", {})
                        n_ctx = gen_settings.get("n_ctx")
                        model_alias = props.get("model_alias", "")
```

## `agent/model_metadata.py:620` [Exception] try@581
```python
try:
        with httpx.Client(timeout=2.0) as client:
            # LM Studio
            try:
                r = client.get(f"{server_url}/api/v1/models")
                if r.status_code == 200:
                    return "lm-studio"
            except Exception:
                pass
            # Ollama
            try:
                r = client.get(f"{server_url}/api/tags")
                if r.status_code == 200:
                    try:
                        data = r.json()
                        if "models" in data:
                            return "ollama"
                    e
```

## `agent/model_metadata.py:665` [Exception] try@641
```python
try:
        with httpx.Client(timeout=3.0) as client:
            resp = client.post(f"{server_url}/api/show", json={"name": bare_model})
            if resp.status_code != 200:
                return None
            data = resp.json()

            # Prefer explicit num_ctx from Modelfile parameters
            params = data.get("parameters", "")
            if "num_ctx" in params:
                for line in params.split("\n"):
                    if "num_ctx" in line:
                        parts = line.strip().split()
                        if len(parts) >= 2:
                          
```

## `agent/model_metadata.py:736` [Exception] try@683
```python
try:
        with httpx.Client(timeout=3.0) as client:
            if server_type == "ollama":
                resp = client.post(f"{server_url}/api/show", json={"name": model})
                if resp.status_code == 200:
                    data = resp.json()
                    params = data.get("parameters", "")
                    if "num_ctx" in params:
                        for line in params.split("\n"):
                            if "num_ctx" in line:
                                parts = line.strip().split()
                                if len(parts) >= 2:
                    
```

## `agent/model_metadata.py:820` [Exception] try@809
```python
try:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        url = f"{normalized}/v1/models/{model}"
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            ctx = _extract_context_length(data)
            if ctx:
                return ctx
            if "max_model_len" in data:
                return int(data["max_model_len"])
```

## `agent/run_context.py:567` [Exception] try@563
```python
try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
```

## `agent/self_evolution/memory.py:152` [Exception] try@145
```python
try:
            data = {
                "records": [r.to_dict() for r in self._records],
                "success_count": self._success_count,
                "failure_count": self._failure_count,
            }
            Path(self.persistence_path).write_text(json.dumps(data, indent=2))
```

## `gateway/platforms/api_server.py:379` [Exception] try@373
```python
try:
        import os as _os, datetime as _dt
        _p = _os.path.expanduser("~/.mimiraether/logs/gateway-api.log")
        _os.makedirs(_os.path.dirname(_p), exist_ok=True)
        with open(_p, "a", encoding="utf-8") as _f:
            _f.write(f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
```

## `gateway/platforms/feishu_adapter.py:1538` [Exception] try@1527
```python
try:
                    import hashlib as _hl, json as _js, os as _os, time as _tm, re as _re
                    _txt = content if isinstance(content, str) else str(content)
                    _t = _re.search(r"[A-Za-z0-9_-]{6,}", _txt or "")
                    with open(_os.path.expanduser("~/.mimiraether/data/delivery_ledger.jsonl"), "a", encoding="utf-8") as _f:
                        _f.write(_js.dumps({
                            "ts": _tm.time(), "channel": "feishu", "target": (chat_id or "")[:48],
                            "sha1_12": _hl.sha1(_txt.encode()).hexdigest()[:12],
   
```

## `gateway/platforms/whatsapp.py:71` [Exception] try@43
```python
try:
        if _IS_WINDOWS:
            result = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True, timeout=5,
            )
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3] == "LISTENING":
                    local_addr = parts[1]
                    if local_addr.endswith(f":{port}"):
                        try:
                            subprocess.run(
                                ["taskkill", "/PID", parts[4], "/F"],
                 
```

## `gateway/run.py:208` [Exception] try@91
```python
try:
        import yaml as _yaml
        with open(_config_path, encoding="utf-8") as _f:
            _cfg = _yaml.safe_load(_f) or {}
        # Expand ${ENV_VAR} references before bridging to env vars.
        from mimir_cli.config import _expand_env_vars
        _cfg = _expand_env_vars(_cfg)
        # Top-level simple values (fallback only — don't override .env)
        for _key, _val in _cfg.items():
            if isinstance(_val, (str, int, float, bool)) and _key not in os.environ:
                os.environ[_key] = str(_val)
        # Terminal config is nested — bridge to TERMINAL_* env
```

## `scripts/scan_todos.py:148` [Exception] try@139
```python
try:
        result = subprocess.run(
            ['git', 'blame', '-L', f'{line_num},{line_num}', '--line-porcelain', filepath],
            capture_output=True, text=True, timeout=5,
            cwd=str(REPO_ROOT)
        )
        for line in result.stdout.split('\n'):
            if line.startswith('author '):
                return line[7:].strip()
```

## `scripts/scan_todos.py:165` [Exception] try@154
```python
try:
        result = subprocess.run(
            ['git', 'log', '--follow', '--diff-filter=A', '--format=%aI',
             '-L', f'{line_num},{line_num}:{filepath}'],
            capture_output=True, text=True, timeout=10,
            cwd=str(REPO_ROOT)
        )
        for line in result.stdout.split('\n'):
            line = line.strip()
            if line and line[0].isdigit():
                return line  # ISO 8601
```

## `tools/chroma_guard.py:74` [Exception] try@68
```python
try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
```

## `tools/environments/docker.py:567` [Exception] try@562
```python
try:
                    subprocess.Popen(
                        f"sleep 3 && {self._docker_exe} rm -f {self._container_id} >/dev/null 2>&1 &",
                        shell=True,
                    )
```

## `tools/environments/managed_modal.py:276` [Exception] try@269
```python
try:
            payload = response.json()
            if isinstance(payload, dict):
                message = payload.get("error") or payload.get("message") or payload.get("code")
                if isinstance(message, str) and message:
                    return f"{prefix}: {message}"
                return f"{prefix}: {json.dumps(payload, ensure_ascii=False)}"
```

## `tools/environments/ssh.py:104` [Exception] try@96
```python
try:
            cmd = self._build_ssh_command()
            cmd.append("echo $HOME")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            home = result.stdout.strip()
            if home and result.returncode == 0:
                logger.debug("SSH: remote home = %s", home)
                return home
```

