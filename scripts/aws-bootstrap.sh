#!/usr/bin/env bash
# One-time AWS setup. Run in AWS CloudShell (console → the >_ icon, top bar), signed in
# as an administrator, in the region you deploy to (default us-east-2):
#
#   bash aws-bootstrap.sh <github-owner>/<repo>
#
# It creates:
#   1. A GitHub OIDC identity provider + "hshub-github-deploy" role that ONLY the
#      main branch of <owner>/<repo> can assume (main only changes via reviewed PRs).
#      No access keys exist anywhere.
#   2. The CDK bootstrap stack (S3 asset bucket + deploy roles) for this account/region.
# The deploy role may only assume the CDK bootstrap roles; CloudFormation does the rest.
set -euo pipefail

REPO="${1:-}"
if [[ ! "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  echo "usage: bash aws-bootstrap.sh <github-owner>/<repo>" >&2
  exit 1
fi
REGION="${AWS_REGION:-us-east-2}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
echo "Account $ACCOUNT, region $REGION, repo $REPO"

TEMPLATE="$(mktemp)"
trap 'rm -f "$TEMPLATE"' EXIT
cat > "$TEMPLATE" <<'YAML'
AWSTemplateFormatVersion: "2010-09-09"
Description: GitHub Actions OIDC deploy role for Hades' Star Hub
Parameters:
  Repo:
    Type: String
  CreateProvider:
    Type: String
    AllowedValues: ["true", "false"]
    Default: "true"
Conditions:
  MakeProvider: !Equals [!Ref CreateProvider, "true"]
Resources:
  GitHubOidc:
    Type: AWS::IAM::OIDCProvider
    Condition: MakeProvider
    DeletionPolicy: Retain
    UpdateReplacePolicy: Retain
    Properties:
      Url: https://token.actions.githubusercontent.com
      ClientIdList: [sts.amazonaws.com]
  DeployRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: hshub-github-deploy
      MaxSessionDuration: 3600
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Federated: !If
                - MakeProvider
                - !Ref GitHubOidc  # ARN; also makes the role wait for the provider
                - !Sub arn:${AWS::Partition}:iam::${AWS::AccountId}:oidc-provider/token.actions.githubusercontent.com
            Action: sts:AssumeRoleWithWebIdentity
            Condition:
              StringEquals:
                token.actions.githubusercontent.com:aud: sts.amazonaws.com
                token.actions.githubusercontent.com:sub: !Sub repo:${Repo}:ref:refs/heads/main
      Policies:
        - PolicyName: assume-cdk-bootstrap-roles-only
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action: sts:AssumeRole
                Resource: !Sub arn:${AWS::Partition}:iam::${AWS::AccountId}:role/cdk-hnb659fds-*-${AWS::AccountId}-${AWS::Region}
Outputs:
  DeployRoleArn:
    Value: !GetAtt DeployRole.Arn
YAML

# Create the provider unless one exists that this stack doesn't own. (If this stack owns
# it, keep CreateProvider=true: flipping it would make CloudFormation remove it.)
CREATE_PROVIDER=true
if aws cloudformation describe-stack-resource --region "$REGION" --stack-name hshub-github-oidc \
    --logical-resource-id GitHubOidc >/dev/null 2>&1; then
  CREATE_PROVIDER=true
elif aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text \
    | grep -q 'token.actions.githubusercontent.com'; then
  CREATE_PROVIDER=false
fi

aws cloudformation deploy --region "$REGION" --stack-name hshub-github-oidc \
  --template-file "$TEMPLATE" --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides "Repo=$REPO" "CreateProvider=$CREATE_PROVIDER" --no-fail-on-empty-changeset

# Bootstrap trusts its own account by default (passing --trust for it now requires
# --cloudformation-execution-policies). Pinned to the CLI version CI uses.
CDK_DISABLE_CLI_TELEMETRY=true npx --yes aws-cdk@2.1149.0 bootstrap "aws://$ACCOUNT/$REGION" \
  --termination-protection true --no-notices

ROLE_ARN="$(aws cloudformation describe-stacks --region "$REGION" --stack-name hshub-github-oidc \
  --query "Stacks[0].Outputs[?OutputKey=='DeployRoleArn'].OutputValue" --output text)"
echo
echo "Done. Deploy role (not a secret):"
echo "  $ROLE_ARN"
echo "Set it as the GitHub repository variable AWS_DEPLOY_ROLE_ARN (Settings → Secrets and variables → Actions → Variables)."
