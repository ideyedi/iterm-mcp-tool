# iterm-mcp-tool

에이전트가 iTerm2 세션을 안전하게 다루게 하는 도구다. 터미널 조작과 가드를 담은 코어 라이브러리가 있고, MCP 서버는 그 위의 얇은 껍데기다.

Claude Code·Claude Desktop 에 붙이는 방법은 [연동 가이드](docs/integration.md)에 있다.

## 무엇이 다른가

- **세션은 ID 로 지정한다.** "맨 앞 탭"에 입력하지 않는다. 클라이언트는 자기가 연 세션에만 쓰고, 사용자나 다른 클라이언트가 연 세션은 읽기만 한다. 연 탭에는 클라이언트 이름 배지와 색이 붙는다.
- **명령이 끝났는지는 셸이 알려 준다.** iTerm2 셸 통합의 종료 신호로 종료 코드를 받는다. 도구가 여는 탭에는 셸 통합이 자동으로 붙고, 자세한 설명은 [연동 가이드](docs/integration.md#셸-통합)에 있다.
- **페이저에 갇히지 않는다.** 전용 탭은 페이저를 끄고 열며, 그래도 열리면 읽고 닫는다.
- **멈춘 것과 묻는 것을 구분한다.** 명령이 입력을 기다리며 멈추면 끝난 것으로 치지 않고 그 상태를 그대로 돌려준다.
- **바꾸는 일은 사람이 승인한다.** 조회는 보호 대상(기본값: prod)이어도 바로 실행한다. 상태를 바꾸는 명령과 yes/no 승인 프롬프트는 사용자 승인을 받아야 입력하고, 파일 삭제와 비밀번호 입력은 하지 않는다.
- **출력은 작게 돌려준다.** 마지막으로 읽은 뒤 늘어난 부분만, 길면 앞과 뒤만 남기고, 비밀값 모양은 가린다.

## 도구

- `list_sessions` — 세션 목록과 작업 디렉터리, 호스트, 실행 중인 작업
- `open_session` — 클라이언트 전용 탭 열기
- `close_session` — 자기가 연 탭 닫기. 세션이 끝나면 쉬고 있는 탭은 도구가 글자를 남기고 닫는다
- `approve` — 승인이 필요하다고 돌아온 명령을 사용자 허용 뒤 실행
- `run_command` — 명령을 실행하고 끝날 때까지 기다려 종료 코드와 출력을 돌려줌
- `send_input` — REPL 같은 실행 중인 프로그램에 입력
- `send_key` — Ctrl-C 같은 키 하나 보내기
- `read_output` — 마지막으로 읽은 뒤 늘어난 출력 읽기
- `wait_for` — 명령 종료, 출력 멈춤, 패턴 등장 중 하나를 기다리기

같은 기능을 셸 명령 `iterm-tool` 로도 쓴다.

## 빠른 시작

iTerm2 와 [uv](https://docs.astral.sh/uv/) 가 필요하다. iTerm2 에서 Settings > General > Magic > Enable Python API 를 켠 뒤 서버를 띄운다.

```bash
uvx --from git+https://github.com/ideyedi/iterm-mcp-tool iterm-mcp-tool
```

## 구조

`core` 는 MCP 를 모른다. 터미널별 구현은 `TerminalBackend` 뒤에 있고, 가드는 `Policy`, 소유 세션·읽은 위치·감사 로그는 파일(`StateStore`)에 둔다. 상태를 파일에 두기 때문에 호출마다 새 프로세스로 뜨는 프런트엔드도 같은 `TerminalService` 를 그대로 쓴다.

```
src/iterm_mcp_tool/
├── core/
│   ├── service.py        # 실행·입력·읽기·대기 (프런트엔드가 부르는 API)
│   ├── policy.py         # 가드 규칙
│   ├── backend.py        # 터미널 백엔드 인터페이스
│   ├── iterm_backend.py  # iTerm2 Python API 구현
│   ├── store.py          # 소유 세션, 읽은 위치, 감사 로그
│   ├── output.py         # 출력 줄이기
│   └── redact.py         # 비밀값 가리기
└── mcp_server.py         # MCP 도구 등록
```

## 개발

```bash
uv sync
uv run pytest
```

테스트는 가짜 터미널 백엔드로 돌아서 iTerm2 가 없어도 된다.
