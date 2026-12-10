#!/bin/bash
# Self-test for job-started.sh: run it the way the runner does (/bin/bash -e,
# clean environment) and check that it accepts only the owner's release run.
#
#   actions-runner/hooks/test-job-started.sh

set -u

hook="$(dirname "$0")/job-started.sh"
ok=(GITHUB_REPOSITORY=koval-yurko/meetily-own GITHUB_REF=refs/heads/master
    GITHUB_WORKFLOW_REF=koval-yurko/meetily-own/.github/workflows/release.yml@refs/heads/master
    GITHUB_ACTOR=koval-yurko GITHUB_TRIGGERING_ACTOR=koval-yurko GITHUB_EVENT_NAME=push)
failed=0

# expect <exit code> <overrides...>: later VAR=value entries replace the valid ones.
expect() {
  local want=$1; shift
  env -i "${ok[@]}" "$@" /bin/bash -e "$hook" >/dev/null 2>&1
  local got=$?
  if [[ $got != "$want" ]]; then
    echo "FAIL: want exit $want, got $got for: ${*:-valid push}"
    failed=1
  fi
}

expect 0
expect 0 GITHUB_EVENT_NAME=workflow_dispatch
expect 1 GITHUB_EVENT_NAME=pull_request
expect 1 GITHUB_EVENT_NAME=pull_request_target
expect 1 GITHUB_REF=refs/heads/feature
expect 1 GITHUB_REF=refs/pull/1/merge
expect 1 GITHUB_ACTOR=someone-else
expect 1 GITHUB_TRIGGERING_ACTOR=someone-else
expect 1 GITHUB_WORKFLOW_REF=koval-yurko/meetily-own/.github/workflows/other.yml@refs/heads/master
expect 1 GITHUB_WORKFLOW_REF=koval-yurko/meetily-own/.github/workflows/release.yml@refs/heads/feature
expect 1 GITHUB_REPOSITORY=someone-else/meetily-own
expect 1 GITHUB_EVENT_NAME=

(( failed )) && exit 1
echo "job-started.sh: all cases pass"
