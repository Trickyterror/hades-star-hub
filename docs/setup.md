# First-time setup

About 30 minutes. Some steps need you, the account owner, because they involve
payment details, identity checks or credentials. Those steps are marked 👤.
Nothing in this guide asks you to paste a credential into chat, a commit or a
GitHub setting: tokens only ever go into AWS Secrets Manager.

## 1. 👤 Create and secure the AWS account

1. Go to <https://aws.amazon.com> → **Create an AWS account**. Use an email
   address only you control. Choose the **Basic (free) support** plan.
2. Signed in as root: **IAM** → **Add MFA** for the root user (an authenticator
   app or a passkey).
3. Create an everyday admin login so root stays locked away: **IAM Identity
   Center** → **Enable** → **Users** → add yourself → **AWS accounts** → assign
   your user with the **AdministratorAccess** permission set. Use the access
   portal URL it shows from now on, and enable MFA there too.
4. Switch the console region (top right) to **US West (Oregon) us-west-2**.

## 2. 👤 GitHub settings (Claude can't change repository settings)

The repo is public (branch protection is free on public repos, and nothing in it
is secret). Branch protection matters for security: the AWS deploy role trusts
the `main` branch, so `main` must only change through pull requests that pass CI.

1. **Settings → Rules → Rulesets → New ruleset → New branch ruleset**
   - Name `main`, Enforcement **Active**, Target branches → **Include default branch**
   - ✅ Restrict deletions · ✅ Block force pushes
   - ✅ Require a pull request before merging (required approvals: 0 while you're
     the only maintainer; raise to 1 if anyone else gets write access)
   - ✅ Require status checks to pass → add `Lint, types, security, tests`,
     `Secret scan`, `CDK synth + cdk-nag`
   - Leave the bypass list empty → **Create**
2. **Settings → Actions → General → Fork pull request workflows** → choose
   **Require approval for all external contributors**.
3. **Settings → General → Pull Requests** → ✅ Automatically delete head branches.

## 3. 👤 Bootstrap AWS (one command)

Open **CloudShell** (the `>_` icon in the AWS console top bar, region us-west-2).
Upload `scripts/aws-bootstrap.sh` (Actions → Upload file), then run:

```bash
bash aws-bootstrap.sh <github-owner>/<repo>
```

This creates the GitHub deploy role (only workflows running on your repo's `main`
branch can use it) and bootstraps CDK. It prints a role ARN. That ARN isn't
secret: set it as the repository **variable** `AWS_DEPLOY_ROLE_ARN`
(Settings → Secrets and variables → Actions → **Variables** tab → New repository variable).

Then re-run the **Deploy** workflow (Actions → Deploy → Run workflow). The first
deploy takes about 10 minutes. The site URL appears in the workflow summary.

## 4. 👤 Discord application (slash commands)

1. <https://discord.com/developers/applications> → **New Application**.
2. **General Information**: copy the **Application ID** and **Public Key**. Both
   are public values; put them in `infra/cdk.json` (`discordAppId`,
   `discordPublicKey`) via a pull request, or give them to Claude.
3. **Bot** → **Reset Token** → copy the token **straight into AWS**: Secrets
   Manager → secret whose name starts with `DiscordBotToken` → **Retrieve secret
   value** → **Edit** → replace `REPLACE_ME` with the token → **Save**.
4. After the next deploy, set **Interactions Endpoint URL** (General Information)
   to the stack output `DiscordInteractionsUrl`. Discord checks it immediately.
5. **Installation** → install link with scope `applications.commands` → add the
   app to your server. No bot permissions are needed.

Commands are registered on each deploy and daily. To register right away:
`aws lambda invoke --function-name <RegisterCommandsFunction output> /dev/null`.

## 5. 👤 Keep your Discord channel feed

Your corp's existing Discord webhook URL (Discord channel → Edit Channel →
Integrations → Webhooks → **Copy Webhook URL**) goes into the
`DiscordForwardWebhook…` secret, the same way as the bot token. Every game event
we receive is forwarded there unchanged.

## 6. 👤 Point the game at the hub

In CloudShell, from a copy of this repo (`scripts/show-webhook-url.sh`):

```bash
bash show-webhook-url.sh
```

Paste the printed URL into the game: **Corporation → Settings → Discord
webhook**. Treat it like a password. Start a Red Star; within seconds it should
show in your Discord channel and on the website.

> **If the game rejects the URL** (it may only accept `discord.com` addresses),
> tell Claude: the fallback is a small bot that reads the channel the webhook
> already posts to. It needs a server running 24/7 (about $4–10/month).

## 7. Live White Star feed

Set `whitestarLiveUrl` in `infra/cdk.json` to the live matches file's `https://`
URL (pull request). The 10-minute schedule is only created once a URL is set.

## 8. Alerts and budget

Set `alarmEmail` in `infra/cdk.json` (pull request). After deploying, confirm the
SNS subscription email from AWS (budget alerts need no confirmation). You'll be emailed if
errors occur or spend passes 80% of `monthlyBudgetUsd` (default $10).
