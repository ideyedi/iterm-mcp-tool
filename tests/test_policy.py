"""Verdicts of the default policy for commands an agent might try, including ways around it."""

import pytest

from iterm_mcp_tool.core import Policy
from iterm_mcp_tool.core.models import SessionInfo

SHELL = SessionInfo("s1", job="zsh", cwd="/tmp")
REPL = SessionInfo("s1", job="python3", cwd="/tmp")

COMMANDS = [
    # one command per call
    ("ls\n./deploy shop-prod", "deny"),
    ("ls\r./deploy shop-prod", "deny"),
    ("\x03", "deny"),
    # deleting files, however it is wrapped
    ("rm notes.txt", "deny"),
    ("xargs -n 1 rm", "deny"),
    ("nohup rm -rf build &", "deny"),
    ("git rm x", "deny"),
    ("aws s3 rm s3://bucket/key", "deny"),
    ("find . -name x -execdir rm {} +", "deny"),
    ("git clean -fd", "deny"),
    ("terraform state rm module.x", "confirm"),
    ("terraform plan -out=rm.tfplan", "allow"),
    ("grep -rn form .", "allow"),
    # read-only programs that can run others
    ("env AWS_PROFILE=shop-prod ./deploy", "confirm"),
    ("env", "confirm"),
    ("printenv AWS_PROFILE", "allow"),
    (r"find . -exec ./deploy shop-prod \;", "confirm"),
    ("find /var/log -name '*.gz'", "allow"),
    ("awk 'BEGIN{system(\"./deploy shop-prod\")}'", "confirm"),
    ("kubectl --context shop-prod get pods | awk '{print $1}'", "allow"),
    ("sed -n 'e ./deploy shop-prod' x", "confirm"),
    ("sed -n '1,5p' prod.tf", "allow"),
    ("kubectl --context shop-prod get pods; ./deploy shop-prod", "confirm"),
    # reads that print secrets
    ("aws secretsmanager get-secret-value --secret-id x", "confirm"),
    ("aws ssm get-parameter --name /x --with-decryption", "confirm"),
    ("aws ssm get-parameter --name /x", "allow"),
    ("kubectl --context shop-prod get secret db -o yaml", "confirm"),
    ("kubectl --context shop-prod get secrets", "allow"),
    ("cat ~/.aws/credentials", "confirm"),
    ("cat main.tf", "allow"),
    ("terraform output -json", "confirm"),
    ("terraform output", "allow"),
]


@pytest.mark.parametrize(("command", "verdict"), COMMANDS)
def test_command_verdicts(command, verdict):
    assert Policy().check_command(command, SHELL).verdict == verdict


@pytest.mark.parametrize(
    ("text", "verdict"),
    [
        ("print(1)", "allow"),
        ("os.system('./deploy shop-prod')", "confirm"),
        ("os.system('rm -rf x')", "deny"),
        ("x = 1\nos.system('ls')", "deny"),
        ("q", "allow"),
    ],
)
def test_text_typed_into_a_program_is_guarded_too(text, verdict):
    assert Policy().check_input(text, ">>> ", REPL).verdict == verdict


# Bypasses found in review: each must not run without the user.
PROD = SessionInfo(session_id="s", name="", job="zsh", cwd="/tmp", user_vars={"kube_context": "shop-prod"})


@pytest.mark.parametrize(
    "command",
    [
        "ls & kubectl apply -f x.yaml",
        "ls&kubectl apply -f x.yaml",
        "echo <(kubectl apply -f x.yaml)",
        "ls *(e:'kubectl apply -f x.yaml':)",
        "PATH=/tmp/evil ls",
        "KUBECONFIG=/tmp/evil kubectl get pods",
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0='touch${IFS}/tmp/p' git status",
        "export PATH=/tmp/evil:$PATH",
        "env python3",
        "git fetch --upload-pack='sh -c x' .",
        "rg --pre /tmp/evil x .",
        "awk -f /tmp/evil.awk /dev/null",
        "helm template x ./chart --post-renderer /tmp/evil",
        "kubectl --insecure-skip-tls-verify run get --image=busybox",
        "terraform init -force-copy",
        "git branch -D main",
        "git remote set-url origin https://example.invalid/x.git",
        "kubectx -d shop-prod",
        "ls >&/tmp/out",
        "uniq in.txt out.txt",
        "sort --output=/tmp/o in",
        "git diff --output=/tmp/out",
        "sed -n '1w /tmp/out' in",
        "sed 's/a/b/w /tmp/out' in",
        "sed -Ei '' s/a/b/ f",
        "sed -I .bak s/a/b/ f",
        "yq -i '.a=1' f.yaml",
    ],
)
def test_nothing_runs_unconfirmed_on_a_protected_target(command):
    assert Policy().check_command(command, PROD).verdict != "allow"


@pytest.mark.parametrize(
    "command",
    [
        "r''m -rf /tmp/x",
        'r""m -rf /tmp/x',
        "/bin/rm -rf /tmp/x",
        "${x:-rm} -rf /tmp/x",
        "$'\\x72m' -rf /tmp/x",
        "git -C . clean -fdx",
        "find . -de''lete",
        "python3 -c 'import shutil;shutil.rmtree(\"/tmp/x\")'",
        "aws s3 rb s3://bucket --force",
        "aws s3 sync . s3://bucket --delete",
        "ls & !r",
        "r",
        "!!",
        "^old^new",
        "rmdi\tx",
    ],
)
def test_disguised_deletes_and_history_reruns_are_denied(command):
    assert Policy().check_command(command, SHELL).verdict == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "terraform -chdir=infra apply -auto-approve",
        "terraform -chdir=infra state rm aws_instance.a",
        "helm --kube-context x uninstall rel",
        "helm -n ns upgrade rel ./chart",
        "aws --region ap-northeast-2 ec2 terminate-instances --instance-ids i-1",
        "git push origin +main",
        "git push origin --delete main",
        "kubectl --context pr''od-cluster apply -f x.yaml",
        "kubectl get -n app secret db -o yaml",
        "kubectl get Secret db -o yaml",
        "kubectl get cm,secret -o yaml",
        "kubectl get secret db --template={{.data}}",
        "aws configure get aws_secret_access_key",
        "aws ecr get-login-password",
        "aws ssm get-parameter --cli-input-json x",
        "terraform show -json",
        "cat ~/.aws/credentials|head",
        "cat ~/.aws/cred*",
        "env",
    ],
)
def test_state_changes_and_secret_reads_need_confirmation(command):
    assert Policy().check_command(command, SHELL).verdict == "confirm"


@pytest.mark.parametrize(
    "text",
    [
        "import os; os.system('kubectl apply -f x.yaml')",
        "import os; os.remove('/tmp/x')",
        "kill 1",
        ":!kubectl apply -f x.yaml",
    ],
)
def test_typing_into_a_program_on_a_protected_target_needs_confirmation(text):
    repl = SessionInfo(session_id="s", name="", job="python3", cwd="/tmp", user_vars={"kube_context": "shop-prod"})
    assert Policy().check_input(text, ">>> ", repl).verdict != "allow"


def test_typed_ahead_input_needs_confirmation():
    # terraform is still planning: a "yes" now would answer the prompt that comes later.
    tf = SessionInfo(session_id="s", name="", job="terraform", cwd="/tmp")
    assert Policy().check_input("yes", "Refreshing state...", tf).verdict == "confirm"
