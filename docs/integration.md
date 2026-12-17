# 연동 가이드

iterm-mcp-tool 을 Claude 에 붙이고, 가드를 환경에 맞게 조정하는 방법이다.

## 1. iTerm2 준비

1. **Python API 켜기.** Settings > General > Magic > Enable Python API.
2. **자동화 권한 허용.** 서버가 처음 연결할 때 macOS 가 "iTerm2 제어" 권한을 묻는다. 허용해야 연결된다.

셸 통합은 따로 설치하지 않아도 된다. 아래 설명대로 도구가 여는 탭에는 자동으로 붙는다.

### 셸 통합

터미널은 글자만 받아 그리기 때문에 어디까지가 프롬프트이고 명령이 언제 끝났는지 모른다. 셸 통합은 iTerm2 가 제공하는 작은 셸 스크립트로, 셸이 그 경계를 터미널에 알려 주게 한다.

- **하는 일.** 셸의 훅(명령 실행 직전·직후에 도는 함수)에 걸려 프롬프트 시작, 명령 시작, 명령 종료 시점마다 화면에 보이지 않는 표시를 보낸다. 종료 표시에는 종료 코드가 들어간다.
- **함께 알려 주는 것.** 현재 디렉터리, 호스트 이름, 사용자 이름.
- **도구가 여는 탭.** 전용 프로파일이 iTerm2 에 들어 있는 셸 통합을 자동으로 불러온다. 셸 설정 파일은 건드리지 않는다.
- **직접 연 탭에도 쓰려면.** `curl -L https://iterm2.com/shell_integration/zsh -o ~/.iterm2_shell_integration.zsh` 로 받고 `~/.zshrc` 에 `source ~/.iterm2_shell_integration.zsh` 한 줄을 넣는다. 도구를 쓰는 데는 필요 없다.
- **SSH 원격.** 원격 셸에는 자동으로 붙지 않는다. 원격에도 설치해야 그쪽 명령의 종료 신호가 온다.

| | 셸 통합 있음 | 없음 |
|---|---|---|
| 종료 코드 | 받음 | 없음 (`exit_code: null`) |
| 완료 판단 | 셸의 종료 신호 | 셸이 앞에 나오고, 출력이 멈추고, 프롬프트가 다시 그려진 시점 |
| 짧은 명령 응답 | 1초 안쪽 | 약 2초 |

## 2. Claude 에 등록

### Claude Code

서버는 상시 떠 있는 프로세스가 아니다. Claude Code 가 세션을 시작할 때 등록된 명령으로 띄우고 세션이 끝나면 같이 끝난다. 한 번 등록하면 재부팅 뒤에도 Claude 를 열 때마다 다시 뜬다. iTerm2 는 따로 켜 두어야 한다.

등록 방식은 둘 중 하나를 고른다.

**GitHub 에서 받아 쓰기** — 다른 Mac 에 설치할 때.

```bash
claude mcp add --scope user iterm -- uvx --from git+https://github.com/ideyedi/iterm-mcp-tool iterm-mcp-tool
```

`uvx` 는 처음 받은 버전을 캐시에 둔다. 새 버전을 받으려면 한 번 갱신한다.

```bash
uvx --refresh --from git+https://github.com/ideyedi/iterm-mcp-tool iterm-mcp-tool
```

**받아 둔 레포를 가리키기** — 코드를 고치며 쓸 때. 고친 내용이 다음 세션에 바로 반영된다. 작업 폴더의 코드를 그대로 실행하므로, 수정 중이라 깨져 있으면 서버도 뜨지 않는다.

```bash
claude mcp add --scope user iterm -- uv run --directory /path/to/iterm-mcp-tool iterm-mcp-tool
```

알아 둘 점:

- `--scope user` 는 `~/.claude.json` 에 적어 어느 폴더에서 열어도 붙게 한다.
- 등록은 새로 여는 세션부터 적용된다. 열려 있던 세션에는 붙지 않는다.
- 같은 이름이 이미 있으면 `already exists` 로 거부된다. 방식을 바꾸려면 지우고 다시 추가한다.

```bash
claude mcp remove --scope user iterm
```

- 연결 상태는 `claude mcp list` 로 본다.
- 처음 호출할 때 macOS 가 iTerm2 제어 권한을 다시 물을 수 있다.

### 이 도구를 먼저 쓰게 하기

어떤 도구를 부를지는 클라이언트가 정한다. 사용자가 지켜봐야 하는 명령을 내장 셸 대신 이 도구로 실행하게 하려면 프로젝트의 `CLAUDE.md` 에 규칙을 적는다.

```markdown
사용자가 터미널에서 지켜보거나 직접 답해야 하는 명령(terraform, 클러스터 변경, 오래 걸리거나 대화형인 명령)은
iterm MCP 도구로 전용 탭을 열어 실행한다. 승인 프롬프트에는 답하지 않고 사용자에게 넘긴다.
```

### Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json` 에 추가한다.

```json
{
  "mcpServers": {
    "iterm": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/ideyedi/iterm-mcp-tool", "iterm-mcp-tool"]
    }
  }
}
```

`uvx` 를 찾지 못하면 `command` 에 절대 경로(`which uvx` 결과)를 적는다.

### 권한 설정

`approve` 의 권한 창이 상태 변경 명령의 승인 창이다. 이 도구는 매번 사용자에게 묻도록 표시(`anthropic/requiresUserInteraction`)돼 있어서, Claude Code 는 자동 허용 모드에서도 호출마다 창을 띄운다. 이 표시를 모르는 클라이언트를 쓰거나 한 겹 더 두려면 `~/.claude/settings.json` 에 규칙을 넣는다.

```json
{
  "permissions": {
    "ask": ["mcp__iterm__approve"]
  }
}
```

나머지는 가드가 걸러 주므로 자동 허용해도 된다. 조회가 아닌 명령은 `run_command` 에서 실행되지 않고 `needs_approval` 로 돌아온다.

## 3. 쓰는 흐름

1. `open_session` 으로 전용 탭을 연다. 클라이언트 이름 배지와 탭 색이 붙는다.
2. `run_command` 로 명령을 실행한다. 결과의 `status` 를 본다.
   - `completed` — 끝났다. `exit_code` 와 `output` 이 있다.
   - `running` — 시간 안에 안 끝났다. `wait_for` 로 기다린다.
   - `waiting_for_input` — 프로그램이 묻고 멈췄다. 사람이 답할지 정한다.
   - `blocked` — 가드가 막았다. `reason` 에 이유가 있다.
   - `needs_approval` — 사용자 승인이 필요하다. 같은 `session_id` 와 글자로 `approve` 를 부르면 앱이 그 호출을 사용자에게 보여 주고, 허용하면 실행된다.
   - 출력이 페이저(less 등)로 열리지 않게 전용 탭에는 `PAGER=cat`, `AWS_PAGER=` 같은 환경 변수를 넣어 둔다. 그래도 페이저가 열리면 첫 화면을 읽고 `q` 로 닫은 뒤 `completed` 로 돌려주며 `reason` 에 그 사실을 적는다.
3. REPL 은 `run_command` 로 띄우고 `send_input` 으로 대화한다.
4. 끝난 탭은 사용자가 볼 수 있게 그대로 둔다. 클라이언트 세션이 끝나 서버가 내려갈 때 도구가 정리한다(아래).
5. 바로 닫아야 하면 `close_session` 을 부른다. 프로그램이 실행 중이면 막히고, `force` 를 주면 그 프로그램째 닫는다. 자기가 연 탭만 닫을 수 있다.

### 세션이 끝날 때 탭 정리

서버는 탭을 열 때 자기 프로세스(pid·시작 시각)를 기록한다. 서버가 내려갈 때(클라이언트가 연결을 끊거나 SIGTERM 을 보낼 때) 자기가 연 탭 중 일이 끝난 것만 닫는다.

- 닫지 않는 탭: 프로그램이 실행 중이거나, 입력을 기다리거나, 사용자 Enter·승인을 기다리는 탭
- 닫기 전에 탭의 글자를 `~/.local/state/iterm-mcp-tool/logs/` 에 남긴다(비밀값 모양은 가림, 본인만 읽기)
- 서버가 정리하지 못하고 죽었으면(앱 강제 종료 등) 다음에 뜨는 서버가 그 탭들을 같은 기준으로 정리한다
- 다른 세션의 서버가 연 탭, CLI 가 연 탭, 사용자가 연 탭은 건드리지 않는다
- 클라이언트가 쉬고 있는 세션의 서버를 내리거나 MCP 를 다시 연결해도 서버가 내려가므로, 그때도 정리된다

`policy.toml` 의 `close_on_exit` 로 고른다.

```toml
# "idle_only"(기본) | "keep_failed"(마지막 명령이 실패한 탭은 남김) | "never"
close_on_exit = "idle_only"
```

사용자가 연 탭과 다른 클라이언트가 연 탭은 `read_output` 으로 읽을 수만 있다.

### 탭 표시

MCP 연결 때 클라이언트가 알려 준 이름으로 누구의 탭인지 표시한다. Claude, Gemini, Codex, Grok, Cursor 는 이름과 색이 정해져 있고, 그 밖의 클라이언트는 이름 그대로 회색으로 표시한다. `policy.toml` 에서 바꾼다. 이 다섯은 탭 아이콘도 붙는다(색 바탕에 이름 앞 두 글자, 각 사 로고는 아니다). 표 이름은 클라이언트 이름의 일부이고, `icon` 에 이미지 경로를 주면 그 이미지를 탭 아이콘으로 쓰며 `icon = ""` 는 아이콘을 뺀다(배지는 글자만 된다).

```toml
[looks.codex]
label = "Codex"
color = [16, 163, 127]
icon = "~/Pictures/codex.png"
```

배지 크기는 탭 하나에만 따로 줄 수 없어서, 처음 탭을 열 때 `~/Library/Application Support/iTerm2/DynamicProfiles/iterm-mcp-tool.json` 에 전용 프로파일을 만든다. 기본 프로파일을 물려받고 배지 크기와 여백만 다르다.

## 4. 가드 조정

가드는 세 갈래로 판단한다.

| 판정 | 대상 | 예 |
|---|---|---|
| 금지 | 파일 삭제, 디스크 파괴, 히스토리 재실행, 비밀값 프롬프트에 입력, 줄바꿈·탭·제어 문자가 든 입력 | `rm`(경로·따옴표·감싸기와 무관), `git rm`, `aws s3 rm`/`rb`, `s3 sync --delete`, `find … -delete`, `git clean`, `shutil.rmtree`, `!!`, `!kub`, `r`, `mkfs` |
| 사용자 승인 | 상태를 바꾸는 명령, 보호 대상에서 조회가 아닌 명령·프로그램 입력, 승인 프롬프트에 답하기, 비밀값을 출력하는 조회 | `terraform apply`, `kubectl apply`, `helm upgrade`, `terraform state rm`, `Enter a value:` 에 `yes`, `get-secret-value`, `kubectl get secret -o yaml`, `env` |
| 바로 통과 | 조회 명령. 보호 대상이어도 통과한다 | `terraform plan`, `kubectl get`, `aws … describe-*`, `aws sso login`, `k9s --readonly`, `export AWS_PROFILE=…` |

- 명령은 셸처럼 나눠 본다. 따옴표·이스케이프를 풀고(`r''m` 은 `rm`), `;`·`|`·`&`·`&&`·`||` 로 나눈 모든 부분이 조회 명령이어야 조회로 인정한다. 프로그램 이름은 경로를 떼고 본다(`/bin/rm` 은 `rm`).
- 실행할 때 글자가 만들어지는 명령(`$`, 백틱, `<( )`), 묶음(`( )`, `{ }`, zsh 글롭 한정자), 백그라운드 실행(`&`), 파일로 리다이렉트는 조회로 보지 않는다. 프로그램 이름 자리에 `$` 가 오면 금지다.
- 앞에 붙은 `VAR=값` 은 `AWS_PROFILE`·`LANG` 같은 몇 가지만 조회로 인정한다. `PATH=`, `KUBECONFIG=`, `GIT_*` 는 실행되는 프로그램을 바꿀 수 있어서다.
- 조회 프로그램이라도 다른 프로그램을 띄우거나 파일을 쓰는 옵션은 조회로 보지 않는다(`find -exec`, `awk -f`·`system()`, `sed w`·`-i`, `rg --pre`, `helm --post-renderer`, `git --output`, `terraform init -force-copy`).
- 사용자 승인은 MCP 의 elicitation 으로 묻는다. 클라이언트가 이를 지원하지 않으면 `needs_approval` 을 돌려주고, 같은 글자로 `approve` 도구를 부르게 한다. 그 호출에 뜨는 클라이언트의 권한 창이 승인 창 역할을 한다.
- 승인 하나는 한 번만 쓰인다. 10분이 지나거나, 그사이 다른 호출이 오거나, 화면(실행 중인 프로그램과 마지막 줄)이 바뀌면 무효다.
- `approve` 는 클라이언트가 매번 묻도록 표시돼 있다. 클라이언트가 이 표시를 따르지 않고 자동 허용하면 승인 없이 통과하므로, "권한 설정"의 규칙으로 한 겹 더 둘 수 있다.
- 승인을 탭에서 받고 싶으면 `unconfirmed = "type_only"` 로 바꾼다. 명령을 탭에 입력만 하고(`awaiting_user`) 사용자가 Enter 를 누르면 실행된다.
- 삭제는 승인으로도 통과하지 않는다. 사용자가 직접 한다.
- 한 번에 명령 하나다. 줄바꿈이 든 명령은 두 번째 줄이 검사 없이 실행되므로 막는다.
- `send_input(enter=False)` 로 나눠 보낸 글자는 이어 붙인 한 줄로 검사하고, Enter 는 그 줄을 검사한다. 셸에서는 위·아래·좌우·탭 키를 받지 않는다(히스토리·자동 완성은 가드가 볼 수 없다). 셸 명령은 `run_command` 로 통째로 보낸다.
- REPL·편집기·페이저에 넣는 글자도 검사한다. 삭제 함수는 금지, 명령 실행(`os.system`, `subprocess`, vim `:!`)은 승인이다. 보호 대상 세션에서는 프로그램 입력 모두 승인을 받는다. 프로그램이 아직 입력을 기다리지 않을 때 미리 보내는 글자도 승인을 받는다(나중에 뜰 승인 프롬프트에 먼저 답하는 것을 막는다).

기본값은 `~/.config/iterm-mcp-tool/policy.toml` 로 덮어쓴다. 적지 않은 키는 기본값이 유지되고, 모르는 키가 있으면 서버가 오류를 낸다.

```toml
# 보호 대상: 명령이나 세션 컨텍스트에 걸리면 사용자 확인을 거친다
protected_patterns = ['(?i)(?<![a-z])prod(?![a-z])|production']

# 승인 프롬프트에 답하는 것: "confirm"(기본, 사용자 승인 뒤 입력) | "deny" | "allow"
approval_prompts = "confirm"

# 확인 창을 띄울 수 없을 때: "ask_tool"(기본, approve 호출의 권한 창으로 승인) | "type_only" | "deny"
unconfirmed = "ask_tool"

# 사용자가 연 세션에도 쓰기 허용 (기본 false)
write_unowned = false
```

| 키 | 뜻 |
|---|---|
| `deny_patterns` | 절대 입력하지 않는 명령 |
| `confirm_patterns` | 사용자 확인 뒤에만 입력하는 명령 |
| `protected_patterns` | 보호 대상 이름 |
| `read_only_patterns` | 보호 대상이어도 확인 없이 통과하는 조회 명령 |
| `approval_prompt_patterns` | 승인 프롬프트로 보는 화면 |
| `secret_prompt_patterns` | 비밀값 프롬프트로 보는 화면 |
| `context_vars` | 세션에서 읽어 올 사용자 변수 이름 |
| `looks` | 클라이언트별 탭 표시 |
| `session_env` | 전용 탭에 넣는 환경 변수(기본: 페이저 끄기) |
| `pagers`, `quit_pagers` | 페이저로 보는 프로그램 이름, 자동으로 닫을지 |

전체 키와 기본값은 [`core/policy.py`](../src/iterm_mcp_tool/core/policy.py) 의 `Policy` 에 있다.


## 5. 셸에서 쓰기 (CLI)

같은 라이브러리와 가드를 셸 명령으로도 쓴다. 호출마다 새 프로세스지만 소유 탭과 읽은 위치는 상태 파일에 있어 이어진다.

```bash
uv run --directory /path/to/iterm-mcp-tool iterm-tool open my-work
```

| 명령 | 하는 일 |
|---|---|
| `list` | 세션 목록. `*` 는 이 CLI 가 연 탭 |
| `open [이름]` | 탭 열기. 세션 ID 를 출력 |
| `run ID "명령"` | 실행하고 기다림. 종료 코드를 그대로 돌려줌 |
| `read ID`, `wait ID` | 새 출력 읽기, 끝날 때까지 기다리기 |
| `send ID "글자"`, `key ID 키` | 실행 중인 프로그램에 입력 |
| `close ID [--force]` | 탭 닫기 |

- 확인이 필요한 명령은 제어 터미널(`/dev/tty`)에서 y/N 으로 묻는다. 파이프(`yes |`)로는 답할 수 없고, 터미널이 없는 곳(스크립트, 에이전트의 셸)에서는 거부된다.
- CLI 는 `cli` 라는 클라이언트로 동작한다. MCP 로 연 탭에는 쓰지 못한다.
- 종료 코드: 명령의 종료 코드, 막힘 3, 아직 실행 중·입력 대기 4.
- `--json` 을 주면 결과를 JSON 으로 출력한다.

## 6. 세션 컨텍스트 알려 주기

가드는 명령 글자만으로는 지금 셸이 어느 클러스터·계정을 보고 있는지 모른다. 셸이 iTerm2 사용자 변수로 알려 주면 그 값도 `protected_patterns` 와 대조하고, 결과의 `context` 에 함께 돌려준다.

`~/.zshrc` 에 아래 함수를 둔다(zsh 기준). 셸 통합을 직접 불러오고 있다면 그 줄보다 **앞에** 둔다.

```zsh
iterm2_print_user_vars() {
  iterm2_set_user_var kube_context "$(kubectl config current-context 2>/dev/null)"
  iterm2_set_user_var aws_profile "${AWS_PROFILE:-}"
  iterm2_set_user_var git_branch "$(git branch --show-current 2>/dev/null)"
}
```

다른 이름의 변수를 쓰려면 `policy.toml` 의 `context_vars` 에 이름을 넣는다.

## 7. 상태와 로그

`~/.local/state/iterm-mcp-tool/` 에 둔다.

- `sessions.json` — 도구가 연 세션, 연 서버 프로세스, 세션별로 마지막으로 읽은 위치
- `logs/` — 세션이 끝날 때 닫은 탭의 글자. 감사 로그와 같은 기간(`audit_keep_days`)이 지나면 지운다
- `audit.jsonl` — 입력한 명령과 가드 판정. 비밀값 모양은 가려서 적는다. 5 MB 를 넘으면 `audit.jsonl.1` 로 넘기고 3개까지 두며, 30일 지난 기록은 지운다. `policy.toml` 의 `audit_max_mb`, `audit_keep_files`, `audit_keep_days` 로 바꾼다(`audit_keep_days = 0` 은 기간 제한 없음)

## 8. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| `cannot reach iTerm2` | iTerm2 실행 여부, Python API 설정, 자동화 권한 |
| `exit_code` 가 항상 `null` | 전용 프로파일(`iterm-mcp-tool`)로 열린 탭인지, SSH 원격이라면 원격에 셸 통합이 있는지 |
| `this session ... is read-only` | 이 클라이언트가 `open_session` 으로 연 세션에 입력해야 한다 |
| `the session is busy running ...` | 실행 중인 프로그램이 있다. `wait_for` 로 기다리거나 `send_key` 로 멈춘다 |
| `approve` 가 묻지 않고 실행됨 | 클라이언트가 매번 묻기 표시를 따르지 않는다. 권한 설정에 `mcp__iterm__approve` 를 `ask` 로 넣는다 |
| `nothing is waiting for approval` | 원래 호출을 먼저 하지 않았거나, 글자가 다르거나, 10분이 지났다 |
| `the user declined it` | 확인 창에서 거절했다 |
