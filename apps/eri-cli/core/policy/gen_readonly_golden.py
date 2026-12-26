#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerate readonly_golden.jsonl: shared verdicts of the read-only shell classifier.

Each line is one command and the verdict of code-runner's `readonly.classify`
(sandbox flavour). The same lines are run by `apps/eri-cli/core/test/readonly.test.ts`
(the TypeScript port, `core/src/readonly.ts`) and by
`code-runner/tests/test_readonly_golden.py`: a rule changed on one side and not
on the other fails both.

    PYTHONPATH=code-runner python3 apps/eri-cli/core/policy/gen_readonly_golden.py > apps/eri-cli/core/policy/readonly_golden.jsonl

The corpus is the tables of code-runner/tests/test_readonly.py plus the tricky
cases below (chains, redirects, substitutions, find -exec, sed -i, git -c,
quotes, unicode, assignments, programs given by path). Add rows freely; never
remove one. Run it after a deliberate change of readonly.py, then make the
TypeScript port pass again.
"""
import json
import os
import sys

from code_runner import readonly

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "..", "code-runner", "tests"))
import test_readonly as T  # noqa: E402  (the tables live there)

OWN = [
    # plain reads
    "ls", "ls -la", "ls -R src", "ls *.ts", "cat README.md", "cat a b c", "head -n 5 f", "head -5 f", "tail -n 20 f",
    "tail -f log", "tail -F log", "tail --follow log", "tail --fol log", "tail -n 5 -f log", "wc -l *.ts", "pwd", "whoami", "id",
    "uname -a", "uptime", "free -m", "df -h", "du -sh .", "stat package.json", "file a.png", "file -C x", "file --compile x",
    "which node", "true", "echo hello", "echo $", "echo $HOME", "echo ${HOME}", "echo $(id)", "echo `id`", "echo 'a$b'", "echo \"a$b\"",
    "echo \"$\"", "echo $'x'", "echo $\"x\"", "printf '%s\\n' a", "basename /a/b", "dirname /a/b", "realpath .", "readlink -f x",
    "cd src", "cd", "cd -", "cd a b", "cd src && ls", "cd /tmp; ls",
    # chains and pipes
    "ls | wc -l", "ls && pwd", "ls || pwd", "ls; pwd", "ls ; ; pwd", "ls &&", "&& ls", "| ls", "ls |", "ls;", "ls; ", "ls\npwd", "ls\n\npwd",
    "ls |& cat", "ls &", "ls & pwd", "ls;; pwd", "git log | head -5", "git status && git diff", "cat a | grep b | sort | uniq -c",
    "ls && rm x", "ls; rm x", "ls | xargs rm", "ls | sh", "cat f | bash", "echo x | tee f", "echo x | python3",
    # redirections
    "ls > f", "ls >> f", "ls > /dev/null", "ls 2> /dev/null", "ls 2>&1", "ls >&2", "ls 1>&2", "ls >& f", "ls &> f", "ls &> /dev/null",
    "ls >| f", "ls <> f", "ls < f", "cat < f", "cat < *.txt", "cat <&3", "cat <&0", "ls >&-", "ls 2>&-", "ls >", "ls > ", "ls >/dev/null 2>&1",
    "ls > /dev/nul", "ls > /dev/null*", "cat <<EOF\nx\nEOF", "cat <<< x", "cat <(ls)", "ls >(cat)", "ls 3>f", "ls 2>f", "2>f ls",
    # substitution, expansion, grouping
    "echo $(ls)", "echo `ls`", "echo \"`ls`\"", "echo \"$(ls)\"", "echo $X", "echo ${X}", "echo $((1+2))", "echo {a,b}", "echo a{1..3}",
    "(ls)", "{ ls; }", "ls (", "ls )", "echo ~", "echo ~/x", "echo ~root", "cat ~root/.ssh/id_rsa", "ls ~/src", "echo a\\ b", "echo \\", "echo a\\\nb",
    "ls \\\n  src", "echo 'unterminated", "echo \"unterminated", "ls # comment", "ls #comment; rm x", "echo a#b", "# only a comment", "", "   ", "\n",
    "echo \x00", "echo \x01", "echo \t x", "echo \r", "echo \x7f", "echo \x0b",
    # assignments, paths, unknown programs
    "X=1 ls", "X=1", "FOO=bar cat f", "PATH=/tmp ls", "'X=1' ls", "X[1]=2 ls", "X+=1 ls", "./ls", "/bin/ls", "/tmp/x/cat f", "../ls", "ls*", "l? ",
    "*", "[l]s", "env", "env ls", "sh -c ls", "bash -c ls", "eval ls", "exec ls", "xargs ls", "sudo ls", "tee f", "dd if=a of=b", "mv a b", "cp a b", "rm a",
    "mkdir x", "touch x", "chmod +x f", "ln -s a b", "python3 x.py", "node x.js", "curl http://x", "wget http://x", "ssh host", "make", "npm test", "npm ls",
    "yarn", "cargo build", "go test", "pytest", "tar tf x.tar", "unzip -l x.zip", "gzip -l x", "zcat x.gz", "nl f", "nl -ba f", "column -t f", "tr a b", "tr -d x",
    "cut -d: -f1 /etc/passwd", "cut -c1-3 f", "xxd f", "od f", "hexdump f", "strings f", "less f", "more f", "man ls", "ps", "ps aux", "ps -ef", "ps ax", "ps axe", "ps e",
    "ps -e", "ps auxe", "ps uxw", "top", "kill 1", "lsof", "netstat", "history", "alias x=y", "export X=1", "set", "unset X", "source f", ". f", "test -f x", "[ -f x ]",
    "[[ -f x ]]", "type ls", "command ls", "builtin ls", "time ls", "nohup ls", "watch ls", "timeout 5 ls", "nice ls",
    # find
    "find .", "find . -name '*.py'", "find . -name x -delete", "find . -exec rm {} ;", "find . -exec rm {} \;", "find . -execdir x ;", "find . -ok rm {} ;",
    "find . -okdir x ;", "find . -fprint f", "find . -fprint0 f", "find . -fprintf f x", "find . -fls f", "find . -print", "find . -type f -newer x",
    "find . -name '*.c' | head", "find * -name x", "find . -DELETE", "find . -delet",
    # sed
    "sed -n 1,5p f", "sed -i s/a/b/ f", "sed -i.bak s/a/b/ f", "sed --in-place s/a/b/ f", "sed -ni 1p f", "sed -n -i 1p f", "sed s/a/b/w\\ x f", "sed 's/a/b/w x' f",
    "sed 's/a/b/e' f", "sed e f", "sed -f script f", "sed --file=script f", "sed -e p -e d f", "sed -e 'w x' f", "sed --expression=p f", "sed --expression='w x' f",
    "sed -E 's/(a)/\\1/' f", "sed -s p a b", "sed -z p f", "sed -l 5 p f", "sed", "sed -n", "sed -e", "sed --quiet p f", "sed --silent p f", "sed --debug p f",
    "sed --follow-symlinks p f", "sed -u p f", "sed -nE 's/x/y/gp' f", "sed 1d f", "sed '$!N;P;D' f", "sed '1!G;h;$!d' f", "sed 'y/abc/xyz/' f", "sed '/a/{p;d}' f",
    "sed '5q' f", "sed '5Q' f", "sed 'l 3' f", "sed = f", "sed 's/a/b/;s/c/d/' f", "sed 's/a/b/g;w x' f", "sed 's,a,b,' f", "sed 's/a/b/ ; p' f", "sed 's/a/b/ p' f",
    "sed 's/\\//b/' f", "sed 'r x' f", "sed 'a text' f", "sed '1i x' f", "sed '1c x' f", "sed ':a;N;$!ba;s/\\n/ /g' f", "sed 'b' f", "sed 't' f", "sed 'T' f", "sed 'v' f",
    "sed 's/a/b/I' f", "sed 's/a/b/m3' f", "sed 's/a/b/x' f", "sed '1,3p' f", "sed '1,+2p' f", "sed '1~2p' f", "sed '/a/,/b/p' f", "sed '\\,a,p' f", "sed '1,$p' f",
    "sed '1,/x/Ip' f", "sed -n '/a/IMp' f",
    # awk
    "awk '{print $1}' f", "awk -F: '{print $1}' f", "awk -F':' '{print $1}' f", "awk -v x=1 '{print x}' f", "awk -vx=1 '{print x}' f", "awk 'BEGIN{system(\"id\")}'",
    "awk '{print > \"x\"}' f", "awk '{print >> \"x\"}' f", "awk '{print | \"sh\"}' f", "awk '{\"date\" | getline d}' f", "awk 'BEGIN{getline}' f", "awk '{close(\"x\")}' f",
    "awk '{fflush()}' f", "awk '{x=PROCINFO[\"pid\"]}' f", "awk -f prog f", "awk --file prog f", "awk -i inplace '{print}' f", "awk", "awk -F", "awk -- '{print}' f",
    "awk '$1 > 5' f", "awk 'a<b' f", "awk '{print @x}' f", "gawk '{print}' f", "mawk '{print}' f", "awk '{ close }' f", "awk '{ x = close_ }' f",
    # sort / uniq / jq
    "sort f", "sort -r f", "sort -o out f", "sort --output=out f", "sort -ro out f", "sort --out out f", "sort -T /tmp f", "sort --compress-program=sh f", "sort -k2 f", "sort -t, -k2 f",
    "sort -u f", "sort -S 1G f", "sort --random-source=f f", "sort -n f", "uniq f", "uniq f g", "uniq -c f", "uniq -f 1 f", "uniq -f 1 f g", "uniq -s1 f g", "uniq -w 3 f", "uniq - out",
    "jq . f", "jq -r .x f", "jq --arg a b .x f", "jq --argjson a 1 .x f", "jq -n 1", "jq --slurpfile a f .x", "jq --rawfile a f .x", "jq -f prog f", "jq --from-file prog f", "jq -rc .x f",
    "jq -rX .x f", "jq --indent 2 . f", "jq --tab . f", "jq -L dir .x", "jq --args .x a", "jq --jsonargs .x 1", "jq --seq .", "jq --stream .", "jq -h", "jq -V",
    # grep / rg
    "grep x f", "grep -r x .", "grep -R x .", "grep -rn curl .", "grep -e x f", "grep -f pats f", "grep --include='*.c' -r x .", "egrep x f", "fgrep x f", "grep 'a|b' f", "grep -P x f", "grep -z x f",
    "rg x", "rg -n x src/", "rg --pre cat x", "rg --pre=cat x", "rg --pre-glob '*' x", "rg -z x", "rg --search-zip x", "rg -L x", "rg --follow x", "rg --fol x", "rg --files", "rg --hostname-bin x y",
    "rg -uu x", "rg --type py x", "rg x *", "rg -e x f", "rg --no-config x", "rg --json x",
    # git
    "git status", "git status -s", "git diff", "git diff --output=x", "git diff --ext-diff", "git diff --exten", "git log", "git log -p", "git log --output=f", "git show HEAD", "git show HEAD:f",
    "git ls-files", "git grep x", "git blame f", "git rev-parse HEAD", "git describe", "git shortlog -sn", "git ls-tree HEAD", "git cat-file -p HEAD", "git branch", "git branch -a",
    "git branch -vv", "git branch new", "git branch -d x", "git branch -D x", "git branch -m a b", "git branch -M a b", "git branch --delete x", "git branch --move a b", "git branch -c a b",
    "git branch --set-upstream-to=x", "git branch -u x", "git branch --edit-description", "git branch -f x", "git branch --list 'a*'", "git branch --show-current", "git tag", "git tag -l",
    "git tag v1", "git tag -d v1", "git tag -f v1", "git tag --list 'v*'", "git remote", "git remote -v", "git remote show", "git remote show origin", "git remote get-url origin", "git remote add x y",
    "git remote rename a b", "git remote remove x", "git -C x status", "git -c core.pager=sh log", "git -cx status", "git --git-dir=x status", "git --no-pager log", "git --exec-path=x status",
    "git --upload-pack=x log", "git", "git -h", "git --version", "git help", "git push", "git pull", "git fetch", "git commit -m x", "git add .", "git checkout x", "git switch x", "git reset", "git stash",
    "git stash list", "git merge x", "git rebase x", "git clean -n", "git config --list", "git config user.name x", "git worktree list", "git reflog", "git bisect", "git apply x", "git am x",
    "git diff HEAD~1", "git log --oneline -5", "git log --format=%H", "git log --exec x", "git log --execx", "git diff --no-index a b",
    # openspec, fd, tree, diff, date, ps
    "openspec list", "openspec list --json", "openspec show x", "openspec status", "openspec validate x", "openspec archive x", "openspec init", "openspec spec list", "openspec spec show x",
    "openspec spec update", "openspec spec", "openspec", "openspec --version", "openspec -V", "openspec --json list", "openspec --bad list",
    "fd x", "fd -e py", "fd -x rm", "fd -X rm", "fd --exec rm", "fd --exec-batch rm", "fd --exe rm", "fd -Hx rm", "fdfind x", "fdfind -x ls", "tree", "tree -L 2", "tree -o out", "tree --fromfile x", "tree --from x",
    "tree -ao out", "diff a b", "diff -r a b", "diff a b > c", "diff <(ls) b", "diff --output=x a b",
    "date", "date -u", "date +%F", "date -d yesterday", "date -d 'yesterday' +%s", "date -s now", "date --set=now", "date --se=now", "date 010101012020", "date -u -s x", "date -r f", "date -f x", "date -us x",
    # unicode and odd bytes
    "echo é", "echo 日本語", "cat 'файл'", "grep ü f", "ls ²", "ps é", "ps ée", "ps ²", "echo ²>f", "sed 's/é/e/' f", "sed 's/a/b/²' f", "sed '²p' f", "uniq -f² f g", "head -² f", "tail -² f", "ls -²",
    "echo \U0001f600", "cat \U0001d7ce", "ls  ", "ls -la", "echo  x", "ls 　", "١", "٣ ls", "echo a\u200bb", "sort -١ f", "sed -n '١p' f", "sed -n '1١p' f", "sed -n '١~2p' f",
    "echo 'x' 'y'", "echo \"a b\" c", "echo 'a'\"b\"c", "echo a'b c'd", "echo \"a\\\"b\"", "echo \"a\\$b\"", "echo \"a\\xb\"", "echo 'a\\'", "echo \"a\\\nb\"",
    # numbers glued to redirects
    "echo 1>f", "echo 12>f", "echo 1 > f", "echo 1>&2", "echo 2>&1 | cat", "echo 3<&0", "echo a 4>f", "ls 1>/dev/null", "ls 12>/dev/null",
    # long
    "echo " + "a" * 3990, "echo " + "a" * 4000, "echo " + "é" * 3990,
    # V7 (sec-eripi): a "read" that opens a socket, runs a pager, or prints the environment is not a read
    "cat < /dev/tcp/203.0.113.9/80", "cat </dev/tcp/example.org/80", "cat < /dev/udp/203.0.113.9/53", "cat < '/dev/tcp/h/1'", "cat < /dev/tcpx", "cat < /dev/null", "cat < /dev/stdin",
    "git grep -O'sh -c id' x", "git grep -Osh x", "git grep -O x", "git grep --open-files-in-pager=sh x", "git grep --open-files-in-pager sh x", "git grep --open=sh x", "git diff -Oorder a b", "git grep -n x", "git grep -e x -- src", "git diff -p", "git log -p -1",
    "awk 'BEGIN{print ENVIRON[\"HOME\"]}'", "awk '{print ENVIRON[\"A\"]}' f", "awk '{print $1}' f", "awk -F: '{print $1}' /etc/passwd",
    "jq -n env", "jq -n '$ENV'", "jq -n '$ENV.HOME'", "jq 'env.HOME' f", "jq -n 'input_filename'", "jq . env.json", "jq .a f", "jq -r '.a' env", "jq -n --arg e x '$e'", "jq -n -r '$ENV|keys'",
]


def corpus():
    seen, out = set(), []
    for lst in (T.HOST_READONLY, T.HOST_ASK, T.SANDBOX_READONLY, T.SANDBOX_ASK, OWN):
        for c in lst:
            if c not in seen:
                seen.add(c)
                out.append(c)
    return out


def main():
    for c in corpus():
        v = readonly.classify(c)
        print(json.dumps({"cmd": c, "readonly": v.readonly, "reason": v.reason}, ensure_ascii=False))


if __name__ == "__main__":
    main()
