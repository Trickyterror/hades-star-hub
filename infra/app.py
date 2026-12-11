#!/usr/bin/env python3
"""CDK entry point. Configuration lives in cdk.json under the "hshub" context key."""

from __future__ import annotations

import os

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks

from stacks.hshub_stack import HsHubStack, load_config

app = cdk.App()
cfg = load_config(app)
HsHubStack(
    app,
    "HadesStarHub",
    cfg=cfg,
    env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=cfg.region),
    description="Hades' Star Hub: website, API and Discord bot",
)
cdk.Tags.of(app).add("project", "hades-star-hub")
cdk.Aspects.of(app).add(AwsSolutionsChecks(verbose=True))
app.synth()
