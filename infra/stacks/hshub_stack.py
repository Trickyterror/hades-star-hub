"""All AWS resources for Hades' Star Hub, in one stack.

Request paths:
  browser ──► CloudFront ──► S3 (static site, private via OAC)
                         └─► /api/* ──► HTTP API ──► api Lambda ──► DynamoDB (cached 60s at edge)
  game webhook ──► Discord channel ◄── channel-poll Lambda (every minute, bot token) ──► S3 raw + DynamoDB
  (optional, redStarSource=webhook-relay: game ──► /hook/{secret} ──► ingest Lambda ──► Discord webhook)
  Discord ──► HTTP API /discord/interactions ──► interactions Lambda ──► DynamoDB
  EventBridge (every 30 min) ──► whitestar Lambda ──► public GCS bucket ──► S3 raw + DynamoDB
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    RemovalPolicy,
)
from aws_cdk import (
    aws_apigatewayv2 as apigw,
)
from aws_cdk import (
    aws_apigatewayv2_integrations as integrations,
)
from aws_cdk import (
    aws_budgets as budgets,
)
from aws_cdk import (
    aws_cloudfront as cf,
)
from aws_cdk import (
    aws_cloudfront_origins as origins,
)
from aws_cdk import (
    aws_cloudwatch as cw,
)
from aws_cdk import (
    aws_cloudwatch_actions as cw_actions,
)
from aws_cdk import (
    aws_dynamodb as ddb,
)
from aws_cdk import (
    aws_events as events,
)
from aws_cdk import (
    aws_events_targets as targets,
)
from aws_cdk import (
    aws_lambda as lambda_,
)
from aws_cdk import (
    aws_logs as logs,
)
from aws_cdk import (
    aws_s3 as s3,
)
from aws_cdk import (
    aws_s3_deployment as s3deploy,
)
from aws_cdk import (
    aws_secretsmanager as sm,
)
from aws_cdk import (
    aws_sns as sns,
)
from aws_cdk import (
    aws_sns_subscriptions as subs,
)
from aws_cdk import (
    custom_resources as cr,
)
from cdk_nag import NagPackSuppression, NagSuppressions
from constructs import Construct

ROOT = Path(__file__).resolve().parents[2]
LAMBDA_BUILD = ROOT / "build" / "lambda"
PLACEHOLDER = "REPLACE_ME"  # must match hshub.runtime.PLACEHOLDER

CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
)


@dataclass(frozen=True)
class Config:
    region: str
    alarm_email: str
    monthly_budget_usd: int
    discord_app_id: str
    discord_public_key: str
    whitestar_bucket: str
    whitestar_poll_minutes: int
    whitestar_live_url: str
    whitestar_live_poll_minutes: int
    log_retention_days: int
    red_star_source: str  # "discord-channel" (default) or "webhook-relay"
    red_star_channel_ids: tuple[str, ...]
    featured_corp_ids: tuple[str, ...]  # shown first on the White Stars page, in this order
    discord_guild_id: str = ""  # the corp's server: /link and its approvals work only there
    link_approval_channel_id: str = ""  # where officers approve /link requests
    officer_role_ids: tuple[str, ...] = ()  # roles allowed to approve links and link others
    ws_signup_channel_id: str = ""  # White Star signup boards live here
    rse_board_channel_id: str = ""  # the Red Star Event leaderboard lives here
    ws_officer_role_ids: tuple[str, ...] = ()  # roles that manage signups (server admins can too)
    ws_corps_json: str = "[]"  # corps with signups, in board order: id, slot names, hidden at first
    ws_utc_offset: str = "-07:00"  # the clock officers type start dates in
    ws_tz_label: str = "Arizona time"
    corp_display_names_json: str = "{}"  # corp id -> the name the hub shows (Titans o Terror)
    ws_threads_json: str = "[]"  # White Star match threads: corp, slot, team name, role, channel
    welcome_json: str = "{}"  # new-member welcome: channels, roles, corps (hshub/welcome.py)
    qs_alerts_json: str = "[]"  # Quantum Star flare-up alerts: corp, channel, optional role
    digest_json: str = "{}"  # the weekly digest: channel, weekday (0 = Monday), UTC hour
    monthly_digest_json: str = "{}"  # the monthly digest: channel, day of the month, UTC hour
    ice_boost_json: str = "{}"  # the ice planet boost monitor: corp, channel, start_planets
    lore_pages_json: str = "{}"  # the site's History and Charter pages: their Discord channels
    scoreboard_json: str = "{}"  # the live White Star scoreboard: channel, corp, team, name
    alert_channel_id: str = ""  # Discord channel for alarm alerts
    control_role_ids: tuple[str, ...] = ()  # roles allowed on the /control panel (4H)


RED_STAR_SOURCES = ("discord-channel", "webhook-relay")


def load_config(scope: Construct) -> Config:
    c = scope.node.try_get_context("hshub") or {}
    cfg = Config(
        region=c.get("region", "us-east-2"),
        alarm_email=c.get("alarmEmail", ""),
        alert_channel_id=str(c.get("alertChannelId", "")),
        control_role_ids=tuple(str(r) for r in c.get("controlRoleIds", [])),
        monthly_budget_usd=int(c.get("monthlyBudgetUsd", 10)),
        discord_app_id=str(c.get("discordAppId", "0")),
        discord_public_key=c.get("discordPublicKey", ""),
        whitestar_bucket=c["whitestarBucket"],
        whitestar_poll_minutes=int(c.get("whitestarPollMinutes", 30)),
        whitestar_live_url=c.get("whitestarLiveUrl", ""),
        whitestar_live_poll_minutes=int(c.get("whitestarLivePollMinutes", 10)),
        log_retention_days=int(c.get("logRetentionDays", 30)),
        red_star_source=c.get("redStarSource", "discord-channel"),
        red_star_channel_ids=tuple(str(x) for x in c.get("redStarChannelIds", [])),
        featured_corp_ids=tuple(str(x) for x in c.get("featuredCorpIds", [])),
        discord_guild_id=str(c.get("discordGuildId", "")),
        link_approval_channel_id=str(c.get("linkApprovalChannelId", "")),
        officer_role_ids=tuple(str(x) for x in c.get("officerRoleIds", [])),
        ws_signup_channel_id=str(c.get("wsSignupChannelId", "")),
        rse_board_channel_id=str(c.get("rseBoardChannelId", "")),
        ws_officer_role_ids=tuple(str(x) for x in c.get("wsOfficerRoleIds", [])),
        ws_corps_json=json.dumps(c.get("wsCorps", []), separators=(",", ":"), ensure_ascii=False),
        ws_utc_offset=str(c.get("wsUtcOffset", "-07:00")),
        ws_tz_label=str(c.get("wsTimezoneLabel", "Arizona time")),
        corp_display_names_json=json.dumps(
            c.get("corpDisplayNames", {}), separators=(",", ":"), ensure_ascii=False
        ),
        ws_threads_json=json.dumps(c.get("wsThreads", []), separators=(",", ":"), ensure_ascii=False),
        welcome_json=json.dumps(c.get("welcome", {}), separators=(",", ":"), ensure_ascii=False),
        qs_alerts_json=json.dumps(c.get("qsAlerts", []), separators=(",", ":")),
        digest_json=json.dumps(c.get("digest", {}), separators=(",", ":")),
        monthly_digest_json=json.dumps(c.get("monthlyDigest", {}), separators=(",", ":")),
        ice_boost_json=json.dumps(c.get("iceBoost", {}), separators=(",", ":")),
        lore_pages_json=json.dumps(c.get("lorePages", {}), separators=(",", ":")),
        scoreboard_json=json.dumps(c.get("scoreboard", {}), separators=(",", ":")),
    )
    for a in json.loads(cfg.qs_alerts_json):
        if not (
            re.fullmatch(r"[0-9a-f]{64}", str(a.get("corp", "")))
            and str(a.get("channel", "")).isdigit()
            and str(a.get("role", "0") or "0").isdigit()
        ):
            raise ValueError("qsAlerts needs a 64-hex corp, a numeric channel and an optional numeric role")
    w = json.loads(cfg.welcome_json)
    if w:
        flat = [
            w.get(k, "") for k in ("channel", "approval_channel", "guest_role", "member_role", "helper_role")
        ]
        flat += [
            *w.get("approver_roles", []),
            *w.get("drs_roles", {}).values(),
            *w.get("channels", {}).values(),
        ]
        flat += [x.get("role", "") for x in w.get("corps", [])]
        corps_ok = all(
            re.fullmatch(r"[A-Za-z0-9]{1,8}", str(x.get("key", "")))
            and re.fullmatch(r"[0-9a-f]{64}", str(x.get("id", "")))
            for x in w.get("corps", [])
        )
        if not (w.get("corps") and corps_ok and all(str(x).isdigit() for x in flat)):
            raise ValueError("welcome needs numeric channel and role ids and corps with key and 64-hex id")
    for t in json.loads(cfg.ws_threads_json):
        ok = (
            re.fullmatch(r"[0-9a-f]{64}", str(t.get("corp", "")))
            and t.get("slot") in (0, 1)
            and str(t.get("role", "")).isdigit()
            and str(t.get("channel", "")).isdigit()
            and 0 < len(str(t.get("name", ""))) <= 20
        )
        if not ok:
            raise ValueError("wsThreads entries need corp (64 hex), slot 0/1, name, role and channel ids")
    for cid, shown in json.loads(cfg.corp_display_names_json).items():
        if not re.fullmatch(r"[0-9a-f]{64}", cid) or not 0 < len(str(shown)) <= 64:
            raise ValueError("corpDisplayNames maps 64-hex corporation ids to names up to 64 characters")
    snowflakes = (
        cfg.discord_guild_id,
        cfg.link_approval_channel_id,
        *cfg.officer_role_ids,
        cfg.ws_signup_channel_id,
        cfg.rse_board_channel_id,
        *cfg.ws_officer_role_ids,
    )
    if not re.fullmatch(r"[+-]\d{2}:\d{2}", cfg.ws_utc_offset):
        raise ValueError("wsUtcOffset must look like -07:00")
    for corp in json.loads(cfg.ws_corps_json):
        if (
            not re.fullmatch(r"[0-9a-f]{64}", str(corp.get("id", "")))
            or len(corp.get("slots", ["", ""])) != 2
        ):
            raise ValueError("each wsCorps entry needs a 64-hex id and two slot names")
    if not all(r.isdigit() for r in cfg.control_role_ids):
        raise ValueError("controlRoleIds must be numeric Discord role ids")
    if cfg.alert_channel_id and not cfg.alert_channel_id.isdigit():
        raise ValueError("alertChannelId must be a numeric Discord channel id")
    if not all(x == "" or x.isdigit() for x in snowflakes):
        raise ValueError(
            "discordGuildId, linkApprovalChannelId and officerRoleIds must be numeric Discord IDs"
        )
    if not all(len(x) == 64 and all(ch in "0123456789abcdef" for ch in x) for x in cfg.featured_corp_ids):
        raise ValueError("featuredCorpIds must be 64-character lowercase hex corporation IDs")
    if cfg.red_star_source not in RED_STAR_SOURCES:
        raise ValueError(f"redStarSource must be one of {RED_STAR_SOURCES}")
    if not all(x.isdigit() for x in cfg.red_star_channel_ids):
        raise ValueError("redStarChannelIds must be numeric Discord channel IDs")
    return cfg


class HsHubStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, cfg: Config, **kw: object) -> None:
        super().__init__(scope, cid, **kw)  # type: ignore[arg-type]
        if not (LAMBDA_BUILD / "hshub").is_dir():
            raise RuntimeError("Lambda bundle missing: run scripts/build_lambda.sh first")
        self.cfg = cfg
        retention = (
            logs.RetentionDays.ONE_MONTH if cfg.log_retention_days <= 30 else logs.RetentionDays.THREE_MONTHS
        )

        # ------------------------------------------------------------ storage
        log_bucket = s3.Bucket(
            self,
            "AccessLogs",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_PREFERRED,  # CloudFront logging needs ACLs
            lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(90))],
            removal_policy=RemovalPolicy.RETAIN,
        )

        raw_bucket = s3.Bucket(
            self,
            "RawArchive",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=True,
            server_access_logs_bucket=log_bucket,
            server_access_logs_prefix="raw-archive/",
            lifecycle_rules=[s3.LifecycleRule(noncurrent_version_expiration=Duration.days(90))],
            removal_policy=RemovalPolicy.RETAIN,
        )

        site_bucket = s3.Bucket(
            self,
            "Site",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            server_access_logs_bucket=log_bucket,
            server_access_logs_prefix="site/",
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        table = ddb.TableV2(
            self,
            "Table",
            partition_key=ddb.Attribute(name="PK", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="SK", type=ddb.AttributeType.STRING),
            billing=ddb.Billing.on_demand(),
            point_in_time_recovery=True,
            deletion_protection=True,
            removal_policy=RemovalPolicy.RETAIN,
            global_secondary_indexes=[
                ddb.GlobalSecondaryIndexPropsV2(
                    index_name=f"GSI{n}",
                    partition_key=ddb.Attribute(name=f"GSI{n}PK", type=ddb.AttributeType.STRING),
                    sort_key=ddb.Attribute(name=f"GSI{n}SK", type=ddb.AttributeType.STRING),
                )
                for n in (1, 2)
            ],
        )

        # ------------------------------------------------------------ secrets
        # Values are set by a human in the console; they never pass through CI or git.
        relay = cfg.red_star_source == "webhook-relay"
        bot_token = sm.Secret(
            self,
            "DiscordBotToken",
            description="Discord bot token. Set in the console; see docs/setup.md.",
            secret_string_value=cdk.SecretValue.unsafe_plain_text(PLACEHOLDER),
        )

        # ------------------------------------------------------------ functions
        # The bigger settings go in a file in the code bundle (hshub/settings.py reads it):
        # together they outgrow Lambda's 4 KB of environment variables.
        bundled = {
            "CORP_DISPLAY_NAMES": cfg.corp_display_names_json,
            "WS_CORPS": cfg.ws_corps_json,  # team names (Kronos/Gaia) and emblems
            "WS_THREADS": cfg.ws_threads_json,  # match threads: corp, slot, team, role, channel
            "WELCOME": cfg.welcome_json,  # new members: the welcome job and its buttons
            "QS_ALERTS": cfg.qs_alerts_json,  # Quantum Star flare-up alerts
            "DIGEST": cfg.digest_json,  # the weekly digest: channel, weekday, UTC hour
            "MONTHLY_DIGEST": cfg.monthly_digest_json,  # the monthly digest: channel, day, UTC hour
            "ICE_BOOST": cfg.ice_boost_json,  # the ice planet boost monitor: corp, channel
            "LORE_PAGES": cfg.lore_pages_json,  # History and Charter: the channels they're read from
            "SCOREBOARD": cfg.scoreboard_json,  # the live White Star scoreboard: channel, corp, team
            "FEATURED_CORP_IDS": ",".join(cfg.featured_corp_ids),  # our corps, in order
        }
        if (LAMBDA_BUILD / "hshub").is_dir():
            (LAMBDA_BUILD / "hshub_config.json").write_text(
                json.dumps(bundled, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
            )
        code = lambda_.Code.from_asset(str(LAMBDA_BUILD))
        common_env = {
            "TABLE_NAME": table.table_name,
            "LOG_LEVEL": "INFO",
        }

        def fn(
            name: str, handler: str, *, timeout: int, memory: int = 256, env: dict[str, str] | None = None
        ) -> lambda_.Function:
            group = logs.LogGroup(
                self, f"{name}Logs", retention=retention, removal_policy=RemovalPolicy.DESTROY
            )
            return lambda_.Function(
                self,
                name,
                runtime=lambda_.Runtime.PYTHON_3_13,
                architecture=lambda_.Architecture.ARM_64,
                code=code,
                handler=f"hshub.handlers.{handler}",
                timeout=Duration.seconds(timeout),
                memory_size=memory,
                environment={**common_env, **(env or {})},
                tracing=lambda_.Tracing.ACTIVE,
                log_group=group,
            )

        # Red Stars: read the Discord channel the game's webhook posts to (default),
        # or optionally relay the webhook through our own endpoint (ADR 0001/0003).
        channel_fn = fn(
            "ChannelPoll",
            "channel_poll.handler",
            timeout=90,  # stops itself ~15 s early; overlapping runs skip via the lease
            memory=512,
            env={
                "RAW_BUCKET": raw_bucket.bucket_name,
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
                "RED_STAR_CHANNEL_IDS": ",".join(cfg.red_star_channel_ids),
            },
        )
        table.grant_read_write_data(channel_fn)
        raw_bucket.grant_put(channel_fn, "discord/*")
        bot_token.grant_read(channel_fn)
        if cfg.red_star_channel_ids:
            events.Rule(
                self,
                "ChannelPollSchedule",
                schedule=events.Schedule.rate(Duration.minutes(1)),
                targets=[targets.LambdaFunction(channel_fn, retry_attempts=0)],
            )

        ingest_fn: lambda_.Function | None = None
        ingest_secret: sm.Secret | None = None
        if relay:
            ingest_secret = sm.Secret(
                self,
                "IngestPathSecret",
                description="Random path segment authenticating the game webhook (auto-generated).",
                generate_secret_string=sm.SecretStringGenerator(exclude_punctuation=True, password_length=40),
            )
            forward_url = sm.Secret(
                self,
                "DiscordForwardWebhook",
                description="Real Discord webhook URL of the corp channel (set in the console).",
                secret_string_value=cdk.SecretValue.unsafe_plain_text(PLACEHOLDER),
            )
            ingest_fn = fn(
                "Ingest",
                "ingest.handler",
                timeout=15,
                env={
                    "RAW_BUCKET": raw_bucket.bucket_name,
                    "INGEST_SECRET_ARN": ingest_secret.secret_arn,
                    "FORWARD_WEBHOOK_SECRET_ARN": forward_url.secret_arn,
                },
            )
            table.grant_read_write_data(ingest_fn)
            raw_bucket.grant_put(ingest_fn, "webhook/*")
            ingest_secret.grant_read(ingest_fn)
            forward_url.grant_read(ingest_fn)

        api_fn = fn("Api", "api.handler", timeout=10)
        table.grant_read_data(api_fn)

        poll_fn = fn(
            "WhiteStarPoll",
            "whitestar_poll.handler",
            timeout=300,
            memory=512,
            env={
                "RAW_BUCKET": raw_bucket.bucket_name,
                "WHITESTAR_BUCKET": cfg.whitestar_bucket,
            },
        )
        table.grant_read_write_data(poll_fn)
        raw_bucket.grant_put(poll_fn, "whitestar/*")
        events.Rule(
            self,
            "WhiteStarSchedule",
            schedule=events.Schedule.rate(Duration.minutes(cfg.whitestar_poll_minutes)),
            targets=[targets.LambdaFunction(poll_fn, retry_attempts=0)],
        )

        live_fn = fn(
            "WhiteStarLive",
            "whitestar_poll.live_handler",
            timeout=60,
            memory=512,
            env={
                "RAW_BUCKET": raw_bucket.bucket_name,
                "LIVE_FEED_URL": cfg.whitestar_live_url,
            },
        )
        table.grant_read_write_data(live_fn)
        raw_bucket.grant_put(live_fn, "whitestar-live/*")
        if cfg.whitestar_live_url:
            if not cfg.whitestar_live_url.startswith("https://"):
                raise ValueError("whitestarLiveUrl must be an https:// URL")
            events.Rule(
                self,
                "WhiteStarLiveSchedule",
                schedule=events.Schedule.rate(Duration.minutes(cfg.whitestar_live_poll_minutes)),
                targets=[targets.LambdaFunction(live_fn, retry_attempts=0)],
            )

        # ------------------------------------------------------------ HTTP API
        access_logs = logs.LogGroup(
            self, "HttpApiAccessLogs", retention=retention, removal_policy=RemovalPolicy.DESTROY
        )
        http_api = apigw.HttpApi(self, "HttpApi", description="Hades' Star Hub public API")
        http_api.add_routes(
            path="/api/{proxy+}",
            methods=[apigw.HttpMethod.GET],
            integration=integrations.HttpLambdaIntegration("ApiInt", api_fn),
        )
        if ingest_fn is not None:
            http_api.add_routes(
                path="/hook/{secret}",
                methods=[apigw.HttpMethod.POST],
                integration=integrations.HttpLambdaIntegration("IngestInt", ingest_fn),
            )

        stage = http_api.default_stage.node.default_child  # type: ignore[union-attr]
        if not isinstance(stage, apigw.CfnStage):
            raise TypeError("expected CfnStage")
        stage.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_burst_limit=50, throttling_rate_limit=20
        )
        # routeKey (the template, e.g. "POST /hook/{secret}") is logged, never the real path,
        # so the webhook secret can't leak into logs.
        stage.access_log_settings = apigw.CfnStage.AccessLogSettingsProperty(
            destination_arn=access_logs.log_group_arn,
            format=json.dumps(
                {
                    "requestId": "$context.requestId",
                    "ip": "$context.identity.sourceIp",
                    "time": "$context.requestTime",
                    "routeKey": "$context.routeKey",
                    "status": "$context.status",
                    "latencyMs": "$context.responseLatency",
                    "length": "$context.responseLength",
                    "error": "$context.integrationErrorMessage",
                }
            ),
        )

        # ------------------------------------------------------------ CloudFront
        security_headers = cf.ResponseHeadersPolicy(
            self,
            "SecurityHeaders",
            security_headers_behavior=cf.ResponseSecurityHeadersBehavior(
                content_security_policy=cf.ResponseHeadersContentSecurityPolicy(
                    content_security_policy=CSP, override=True
                ),
                strict_transport_security=cf.ResponseHeadersStrictTransportSecurity(
                    access_control_max_age=Duration.days(365), include_subdomains=True, override=True
                ),
                content_type_options=cf.ResponseHeadersContentTypeOptions(override=True),
                frame_options=cf.ResponseHeadersFrameOptions(
                    frame_option=cf.HeadersFrameOption.DENY, override=True
                ),
                referrer_policy=cf.ResponseHeadersReferrerPolicy(
                    referrer_policy=cf.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN, override=True
                ),
            ),
            custom_headers_behavior=cf.ResponseCustomHeadersBehavior(
                custom_headers=[
                    cf.ResponseCustomHeader(
                        header="Permissions-Policy",
                        value="camera=(), microphone=(), geolocation=()",
                        override=True,
                    ),
                ]
            ),
        )
        api_cache = cf.CachePolicy(
            self,
            "ApiCache",
            default_ttl=Duration.seconds(60),
            min_ttl=Duration.seconds(0),
            max_ttl=Duration.minutes(5),
            query_string_behavior=cf.CacheQueryStringBehavior.allow_list("limit", "name"),
            header_behavior=cf.CacheHeaderBehavior.none(),
            cookie_behavior=cf.CacheCookieBehavior.none(),
            enable_accept_encoding_gzip=True,
            enable_accept_encoding_brotli=True,
        )
        api_domain = cdk.Fn.select(2, cdk.Fn.split("/", http_api.api_endpoint))
        dist = cf.Distribution(
            self,
            "Cdn",
            comment="Hades' Star Hub",
            default_root_object="index.html",
            price_class=cf.PriceClass.PRICE_CLASS_100,
            http_version=cf.HttpVersion.HTTP2_AND_3,
            enable_logging=True,
            log_bucket=log_bucket,
            log_file_prefix="cloudfront/",
            default_behavior=cf.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site_bucket),
                viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cf.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=security_headers,
                compress=True,
            ),
            additional_behaviors={
                "/api/*": cf.BehaviorOptions(
                    origin=origins.HttpOrigin(api_domain, protocol_policy=cf.OriginProtocolPolicy.HTTPS_ONLY),
                    viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    allowed_methods=cf.AllowedMethods.ALLOW_GET_HEAD,
                    cache_policy=api_cache,
                    origin_request_policy=cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                    response_headers_policy=security_headers,
                    compress=True,
                ),
            },
        )
        site_url = f"https://{dist.distribution_domain_name}"

        s3deploy.BucketDeployment(
            self,
            "DeploySite",
            sources=[s3deploy.Source.asset(str(ROOT / "web"))],
            destination_bucket=site_bucket,
            distribution=dist,
            distribution_paths=["/*"],
            cache_control=[s3deploy.CacheControl.from_string("public, max-age=300")],
            memory_limit=256,
        )

        # ------------------------------------------------------------ Discord
        interactions_fn = fn(
            "Interactions",
            "interactions.handler",
            timeout=5,
            memory=512,
            env={
                "DISCORD_PUBLIC_KEY": cfg.discord_public_key,
                "SITE_URL": site_url,
                "DISCORD_GUILD_ID": cfg.discord_guild_id,
                "LINK_CHANNEL_ID": cfg.link_approval_channel_id,
                "OFFICER_ROLE_IDS": ",".join(cfg.officer_role_ids),
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
                "CONTROL_ROLE_IDS": ",".join(cfg.control_role_ids),  # 4H: the control panel
            },
        )
        # Writes: Discord<->player links. Token: to post link requests for officers to approve.
        table.grant_read_write_data(interactions_fn)
        bot_token.grant_read(interactions_fn)

        # White Star signups: a job keeps the channel's boards current and starts each White
        # Star on time (every minute, and when a button press asks it to).
        ws_env = {
            "WS_ASSET_URL": f"{site_url}/assets",  # banner and corp emblems (web/assets)
            "WS_UTC_OFFSET": cfg.ws_utc_offset,
            "WS_TZ_LABEL": cfg.ws_tz_label,
        }
        ws_fn = fn(
            "WsBoards",
            "ws_signups.tick",
            timeout=60,
            env={
                **ws_env,
                "WS_CHANNEL_ID": cfg.ws_signup_channel_id,
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
            },
        )
        table.grant_read_write_data(ws_fn)
        bot_token.grant_read(ws_fn)
        if cfg.ws_signup_channel_id:
            events.Rule(
                self,
                "WsBoardsSchedule",
                schedule=events.Schedule.rate(Duration.minutes(1)),
                targets=[targets.LambdaFunction(ws_fn, retry_attempts=0)],
            )
        # Red Star Event leaderboard: members ranked by event points, a live tally for the
        # current season and the final standings of each season before it.
        rse_fn = fn(
            "RseBoard",
            "rse_board.tick",
            timeout=120,
            memory=1024,  # drawing the scoreboard images wants CPU
            env={
                **ws_env,
                "RSE_CHANNEL_ID": cfg.rse_board_channel_id,
                "SITE_URL": site_url,  # the download-as-text button links here
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
            },
        )
        table.grant_read_write_data(rse_fn)
        bot_token.grant_read(rse_fn)
        if cfg.rse_board_channel_id:
            events.Rule(
                self,
                "RseBoardSchedule",
                schedule=events.Schedule.rate(Duration.minutes(3)),
                targets=[targets.LambdaFunction(rse_fn, retry_attempts=0)],
            )
        for k, v in {
            **ws_env,
            "WS_OFFICER_ROLE_IDS": ",".join(cfg.ws_officer_role_ids),
            "WS_TICK_FN": ws_fn.function_name,
        }.items():
            interactions_fn.add_environment(k, v)
        ws_fn.grant_invoke(interactions_fn)
        http_api.add_routes(
            path="/discord/interactions",
            methods=[apigw.HttpMethod.POST],
            integration=integrations.HttpLambdaIntegration("InteractionsInt", interactions_fn),
        )

        # The tsl.rocks tech API token (members' module levels). Created outside CDK so its
        # value never passes through the stack: aws secretsmanager create-secret --name
        # hshub/tsl-tech-token. Referenced by name.
        tsl_token = sm.Secret.from_secret_name_v2(self, "TslTechToken", "hshub/tsl-tech-token")
        register_fn = fn(
            "RegisterCommands",
            "register_commands.handler",
            timeout=30,
            env={
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
                "DISCORD_APP_ID": cfg.discord_app_id,
                "TSL_TOKEN_SECRET_ARN": tsl_token.secret_arn,
            },
        )
        bot_token.grant_read(register_fn)
        tsl_token.grant_read(register_fn)

        # White Star match threads (e.g. Kronos): role, thread, key modules, live updates and
        # nova highlights, from the queue the channel reader fills (hshub/ws_ops.py).
        ws_ops_fn = fn(
            "WsOps",
            "ws_ops.tick",
            timeout=120,
            env={
                "BOT_TOKEN_SECRET_ARN": bot_token.secret_arn,
                "TSL_TOKEN_SECRET_ARN": tsl_token.secret_arn,
                "DISCORD_GUILD_ID": cfg.discord_guild_id,
                "WS_ASSET_URL": f"{site_url}/assets",  # the welcome's banner and emblem
                "SITE_URL": site_url,  # the closing post links the match page
            },
        )
        table.grant_read_write_data(ws_ops_fn)
        bot_token.grant_read(ws_ops_fn)
        tsl_token.grant_read(ws_ops_fn)
        if (
            json.loads(cfg.ws_threads_json)
            or json.loads(cfg.welcome_json)
            or json.loads(cfg.qs_alerts_json)
            or json.loads(cfg.digest_json)
            or json.loads(cfg.monthly_digest_json)
        ):
            events.Rule(
                self,
                "WsOpsSchedule",
                schedule=events.Schedule.rate(Duration.minutes(1)),
                targets=[targets.LambdaFunction(ws_ops_fn, retry_attempts=0)],
            )
        commands_hash = hashlib.sha256((ROOT / "src/hshub/discord.py").read_bytes()).hexdigest()
        provider = cr.Provider(
            self, "RegisterCommandsProvider", on_event_handler=register_fn, log_retention=retention
        )
        cdk.CustomResource(
            self,
            "DiscordCommands",
            service_token=provider.service_token,
            properties={"commandsHash": commands_hash, "appId": cfg.discord_app_id},
        )
        # Also re-register daily, so commands appear within a day of the token being set.
        events.Rule(
            self,
            "RegisterCommandsDaily",
            schedule=events.Schedule.rate(Duration.days(1)),
            targets=[targets.LambdaFunction(register_fn, retry_attempts=0)],
        )

        # The slower slash commands: the interactions function says "thinking…" and invokes this
        # asynchronously; it builds the answer and edits it in through the interaction's token.
        commands_fn = fn(
            "CommandsWorker",
            "commands_worker.handler",
            timeout=60,
            memory=1024,
            env={
                "SITE_URL": site_url,
                "WS_ASSET_URL": f"{site_url}/assets",
                "TSL_TOKEN_SECRET_ARN": tsl_token.secret_arn,
                "OFFICER_ROLE_IDS": ",".join(cfg.officer_role_ids),
            },
        )
        table.grant_read_data(commands_fn)
        tsl_token.grant_read(commands_fn)
        commands_fn.grant_invoke(interactions_fn)
        interactions_fn.add_environment("COMMANDS_WORKER", commands_fn.function_name)

        # ------------------------------------------------------------ alarms & budget
        topic = sns.Topic(self, "Alerts", display_name="Hades' Star Hub alerts", enforce_ssl=True)
        if cfg.alarm_email:
            topic.add_subscription(subs.EmailSubscription(cfg.alarm_email))
        alarm_action = cw_actions.SnsAction(topic)

        def alarm(
            name: str, metric: cw.IMetric, threshold: float = 1, periods: int = 1, what: str = ""
        ) -> None:
            a = cw.Alarm(
                self,
                name,
                metric=metric,
                threshold=threshold,
                evaluation_periods=periods,
                comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
                alarm_description=what or None,  # the Discord alert's plain-words name for it
            )
            a.add_alarm_action(alarm_action)
            a.add_ok_action(alarm_action)  # so the channel hears when it recovers

        five_min = Duration.minutes(5)
        alarm(
            "ApiErrors", api_fn.metric_errors(period=five_min, statistic="Sum"), what="The website's data API"
        )
        alarm(
            "InteractionsErrors",
            interactions_fn.metric_errors(period=five_min, statistic="Sum"),
            what="The Discord bot's slash commands and buttons",
        )
        # The channel poller runs every minute; a brief Discord hiccup is retried next
        # minute, so only alarm on a sustained failure (5+ errors in 15 minutes).
        alarm(
            "ChannelPollErrors",
            channel_fn.metric_errors(period=Duration.minutes(15), statistic="Sum"),
            5,
            what="Reading the game's posts from the webhook channel",
        )
        alarm(
            "WhiteStarPollErrors",
            poll_fn.metric_errors(period=Duration.hours(1), statistic="Sum"),
            threshold=2,
            what="Fetching the public White Star match files",
        )
        alarm(
            "WhiteStarLiveErrors",
            live_fn.metric_errors(period=Duration.hours(1), statistic="Sum"),
            threshold=3,
            what="Reading the live White Star file",
        )
        for name, f, what in (
            ("WsBoards", ws_fn, "The White Star signup boards"),
            ("WsOps", ws_ops_fn, "Kronos threads, the new-member welcome and flare-up alerts"),
            ("RseBoard", rse_fn, "The Red Star Event scoreboard"),
        ):
            alarm(
                f"{name}Errors", f.metric_errors(period=Duration.minutes(15), statistic="Sum"), 5, what=what
            )
        # Errors a job catches and logs (so the rest of its run goes on) don't fail the
        # function; count their tracebacks and alarm when they keep happening.
        for name, f, what in (
            ("ChannelPoll", channel_fn, "Reading the game's posts from the webhook channel"),
            ("Api", api_fn, "The website's data API"),
            ("WsBoards", ws_fn, "The White Star signup boards"),
            ("WsOps", ws_ops_fn, "Kronos threads, the new-member welcome and flare-up alerts"),
            ("RseBoard", rse_fn, "The Red Star Event scoreboard"),
        ):
            caught = logs.MetricFilter(
                self,
                f"{name}Tracebacks",
                log_group=f.log_group,
                metric_namespace="HadesStarHub",
                metric_name=f"{name}Tracebacks",
                filter_pattern=logs.FilterPattern.any_term("Traceback"),
                metric_value="1",
            )
            alarm(
                f"{name}TracebacksAlarm",
                caught.metric(period=Duration.minutes(30), statistic="Sum"),
                5,
                what=f"{what} (errors it caught and logged)",
            )
        if ingest_fn is not None:
            alarm("IngestErrors", ingest_fn.metric_errors(period=five_min, statistic="Sum"))
            # Handled failures inside ingest (store/archive) are logged, not thrown, so the
            # game's message still reaches Discord; alarm on them via a metric filter.
            ingest_failures = logs.MetricFilter(
                self,
                "IngestFailures",
                log_group=ingest_fn.log_group,
                metric_namespace="HadesStarHub",
                metric_name="IngestFailures",
                filter_pattern=logs.FilterPattern.any_term(
                    "store failed", "archive failed", "forward failed"
                ),
                metric_value="1",
            )
            alarm("IngestFailuresAlarm", ingest_failures.metric(period=five_min, statistic="Sum"))
        alarm(
            "Api5xx",
            http_api.metric_server_error(period=five_min),
            threshold=5,
            what="The website's data API",
        )

        # Every alarm change, posted to the officers' channel.
        if cfg.alert_channel_id:
            alert_fn = fn(
                "AlertNotifier",
                "alerts.handler",
                timeout=20,
                env={"BOT_TOKEN_SECRET_ARN": bot_token.secret_arn, "ALERT_CHANNEL_ID": cfg.alert_channel_id},
            )
            bot_token.grant_read(alert_fn)
            table.grant_read_data(alert_fn)  # the control panel's 'failure alerts' switch
            topic.add_subscription(subs.LambdaSubscription(alert_fn))

        if cfg.alarm_email:
            budgets.CfnBudget(
                self,
                "MonthlyBudget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_type="COST",
                    time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=cfg.monthly_budget_usd, unit="USD"),
                ),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(
                            notification_type=kind,
                            comparison_operator="GREATER_THAN",
                            threshold=pct,
                            threshold_type="PERCENTAGE",
                        ),
                        subscribers=[
                            budgets.CfnBudget.SubscriberProperty(
                                subscription_type="EMAIL", address=cfg.alarm_email
                            )
                        ],
                    )
                    for kind, pct in (("ACTUAL", 80), ("FORECASTED", 100))
                ],
            )

        # ------------------------------------------------------------ outputs
        cdk.CfnOutput(self, "SiteUrl", value=site_url)
        cdk.CfnOutput(self, "DiscordInteractionsUrl", value=f"{http_api.api_endpoint}/discord/interactions")
        cdk.CfnOutput(self, "BotTokenSecretArn", value=bot_token.secret_arn)
        cdk.CfnOutput(self, "ChannelPollFunction", value=channel_fn.function_name)
        if ingest_secret is not None:
            cdk.CfnOutput(
                self,
                "WebhookBaseUrl",
                value=f"{http_api.api_endpoint}/hook/",
                description="Append the IngestPathSecret value (scripts/show-webhook-url.sh does this)",
            )
            cdk.CfnOutput(self, "IngestSecretArn", value=ingest_secret.secret_arn)
        cdk.CfnOutput(self, "RegisterCommandsFunction", value=register_fn.function_name)

        self._suppressions()

    def _suppressions(self) -> None:
        """Every cdk-nag finding we accept, with the reason. Anything new fails CI."""
        NagSuppressions.add_stack_suppressions(
            self,
            [
                NagPackSuppression(
                    id="AwsSolutions-IAM4",
                    reason=(
                        "AWSLambdaBasicExecutionRole is only used by CDK-managed helper functions "
                        "(BucketDeployment, custom resource provider, auto-delete objects)."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-IAM5",
                    reason=(
                        "Wildcards come from CDK grant helpers scoped to one bucket prefix / table and "
                        "its indexes, X-Ray PutTraceSegments (no resource-level support) "
                        "and CDK helper functions."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-L1",
                    reason=(
                        "Our functions use Python 3.13 (latest); "
                        "CDK-managed helper functions pin their own runtime."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-SMG4",
                    reason=(
                        "Third-party credentials (Discord token, Discord webhook URL) can't be auto-rotated; "
                        "manual rotation is documented in docs/runbook.md. The ingest secret is rotatable by "
                        "re-generating it and updating the game setting."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-SNS2",
                    reason=("Alert topic carries no sensitive data; SSE-KMS would add a CMK cost."),
                ),
                NagPackSuppression(
                    id="AwsSolutions-CFR1", reason="Public stats site; no geo restriction needed."
                ),
                NagPackSuppression(
                    id="AwsSolutions-CFR2",
                    reason=(
                        "WAF (~$6+/month) not justified at this scale; API Gateway throttling and CloudFront "
                        "caching cap abuse. Revisit if traffic grows (docs/adr/0002-security-model.md)."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-CFR4",
                    reason=(
                        "Default *.cloudfront.net certificate is used until a custom domain is added; "
                        "TLSv1.2_2021 applies automatically once one is."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-APIG1",
                    reason=(
                        "Access logging is configured on the default stage via the CfnStage escape hatch."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-APIG4",
                    reason=(
                        "Public read-only API; /hook (relay mode only) uses an unguessable secret path and "
                        "/discord/interactions by Ed25519 request signatures checked in the handler."
                    ),
                ),
                NagPackSuppression(
                    id="AwsSolutions-S1",
                    reason=("The access-log bucket itself does not log to another bucket (would recurse)."),
                ),
            ],
        )
