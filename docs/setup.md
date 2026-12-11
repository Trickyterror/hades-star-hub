# First-time setup

About 30 minutes. Some steps need you, the account owner, because they involve
payment details, identity checks or credentials. Those steps are marked 👤.
Nothing in this guide asks you to paste a credential into chat, a commit or a
GitHub setting: tokens only ever go into AWS Secrets Manager.

## 1. 👤 Create and secure the AWS account

1. Go to <https://aws.amazon.com> → **Create an AWS account**. Use an email
   address only you control and a strong, unique root password.
2. **Choose the Paid plan.** The site runs for good, and the Free plan stops
   after 6 months and blocks some services. New accounts still get the Free Tier
   credits on the Paid plan, and our budget alarm caps surprises.
3. Card, phone verification, **Basic support (free)**. Wait for the "account
   ready" email (usually minutes).
4. Signed in as root: account menu (top right) → **Security credentials** →
   **Assign MFA device** (an authenticator app or a passkey).
5. Create an everyday admin login so root stays locked away. **IAM → Users →
   Create user**: name e.g. `admin`, ✅ *Provide user access to the AWS Management
   Console*, custom password → **Attach policies directly → AdministratorAccess**
   → Create. Note the account-specific sign-in URL it shows. Sign out of root,
   sign in as `admin`, and add MFA to it as well (IAM → Users → admin →
   Security credentials → Assign MFA device).
   *Don't* enable IAM Identity Center or AWS Organizations: either one creates
   an Organization, which makes Free Tier credits expire immediately.
6. Switch the console region (top right) to **US West (Oregon) us-west-2**.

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

## 4. 👤 Discord application (bot + slash commands)

1. <https://discord.com/developers/applications> → your application.
2. **Bot** → **Privileged Gateway Intents** → turn on **Message Content Intent**
   → Save. Without it Discord hides message attachments from bots, and the
   `data.json` files can't be read.
3. **Bot** → **Reset Token** → copy the token **straight into AWS**: Secrets
   Manager → secret whose name starts with `DiscordBotToken` → **Retrieve secret
   value** → **Edit** → replace `REPLACE_ME` with the token → **Save**. Never paste
   it anywhere else.
4. Add the bot to your server with this link (bot + slash commands, permissions
   *View Channels* and *Read Message History* only):
   <https://discord.com/oauth2/authorize?client_id=1580750277252878538&scope=bot+applications.commands&permissions=66560>
   If the webhook channel is private, give the bot's role access to that channel.
5. After the first deploy, set **General Information → Interactions Endpoint URL**
   to the stack output `DiscordInteractionsUrl`. Discord checks it immediately.

Commands are registered on each deploy and daily. To register right away:
`aws lambda invoke --function-name <RegisterCommandsFunction output> /dev/null`.

## 5. 👤 Tell the hub which channel to read

Keep the game's corporation webhook pointed at Discord, as it is today. In
Discord: **User Settings → Advanced → Developer Mode** on, then right-click the
channel the game posts to → **Copy Channel ID**. Channel IDs aren't secret: add
them to `redStarChannelIds` in `infra/cdk.json` (pull request), or send them to
Claude. Several channels are fine.

Within a minute of the deploy, new Red Stars appear on the site. The channel's
**history is backfilled automatically** over the following minutes, so past
events are imported too.

## 6. Optional: webhook relay instead of channel reading

Set `redStarSource` to `"webhook-relay"` to deploy the original relay endpoint
(ADR 0001): the game posts to us and we forward to Discord. It's instant and
doesn't depend on Discord keeping the messages, but it adds a public endpoint
and two more secrets. Not recommended unless channel reading is a problem.

## 7. Live White Star feed

Set `whitestarLiveUrl` in `infra/cdk.json` to the live matches file's `https://`
URL (pull request). The 10-minute schedule is only created once a URL is set.

## 8. Alerts and budget

Set `alarmEmail` in `infra/cdk.json` (pull request). After deploying, confirm the
SNS subscription email from AWS (budget alerts need no confirmation). You'll be emailed if
errors occur or spend passes 80% of `monthlyBudgetUsd` (default $10).
