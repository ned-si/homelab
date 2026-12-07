# ---------------------------------------------------------------------------
# GitHub Actions to AWS without stored keys: the OIDC provider and the two
# roles .github/workflows/tofu.yaml assumes. Plan: read-only on every module's
# resources and state, from pull requests and main. Apply: bootstrap/aws-backup
# and bootstrap/outside-probe only, from main only.
#
# This module and bootstrap/tofu-state are applied by hand, so the apply role
# cannot change its own permissions:
#
#     aws login --profile homelab --region eu-central-1
#     scripts/tofu.sh bootstrap/github-oidc init
#     scripts/tofu.sh bootstrap/github-oidc apply
#
# then store the role ARNs as AWS_PLAN_ROLE_ARN and AWS_APPLY_ROLE_ARN
# (docs/bootstrap.md "Drift detection").
# ---------------------------------------------------------------------------

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  oidc_host  = "token.actions.githubusercontent.com"

  backup_bucket_arn = "arn:aws:s3:::${var.backup_bucket_name}"
  state_bucket_arn  = "arn:aws:s3:::${var.state_bucket_name}"

  # The IAM users bootstrap/aws-backup manages.
  backup_user_arns = [
    "arn:aws:iam::${local.account_id}:user/${var.backup_bucket_name}-*",
    "arn:aws:iam::${local.account_id}:user/homelab-metrics-reader",
  ]
  github_role_arn_pattern = "arn:aws:iam::${local.account_id}:role/homelab-github-tofu-*"

  # The outside probe (bootstrap/outside-probe): a function, its schedule, its
  # log group and two roles.
  probe_name          = "homelab-outside-probe"
  probe_function_arn  = "arn:aws:lambda:${var.region}:${local.account_id}:function:${local.probe_name}"
  probe_schedule_arn  = "arn:aws:scheduler:${var.region}:${local.account_id}:schedule/default/${local.probe_name}"
  probe_log_group_arn = "arn:aws:logs:${var.region}:${local.account_id}:log-group:/aws/lambda/${local.probe_name}"
  probe_role_arn_glob = "arn:aws:iam::${local.account_id}:role/${local.probe_name}-*"
  probe_boundary_arn  = "arn:aws:iam::${local.account_id}:policy/${local.probe_name}-boundary"
  probe_state_key     = "bootstrap/outside-probe/terraform.tfstate"

  # Modules the plan role reads; the apply role writes only aws-backup and
  # outside-probe.
  planned_modules = ["bootstrap/aws-backup", "bootstrap/github-oidc", "bootstrap/tofu-state", "bootstrap/outside-probe"]
}

# ---------------------------------------------------------------------------
# The ceiling of the outside probe's roles: write its own log group, invoke
# its own function, nothing else. The apply role can create those roles only
# with this boundary, so whatever it writes into their policies, they cannot
# reach the backups or anything else in the account.
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "probe_boundary" {
  statement {
    sid       = "OwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.probe_log_group_arn}:*"]
  }

  statement {
    sid       = "InvokeProbe"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.probe_function_arn]
  }
}

resource "aws_iam_policy" "probe_boundary" {
  name        = "${local.probe_name}-boundary"
  description = "Permissions boundary of the outside probe's roles (bootstrap/outside-probe)"
  policy      = data.aws_iam_policy_document.probe_boundary.json
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://${local.oidc_host}"
  client_id_list = ["sts.amazonaws.com"]

  tags = {
    Purpose = "GitHub Actions OIDC for ${var.github_repository}"
  }
}

# ---------------------------------------------------------------------------
# Trust: this repository only. `sub` is `repo:<owner>/<repo>:pull_request` for
# pull request runs and `repo:<owner>/<repo>:ref:refs/heads/main` for pushes,
# schedules and dispatches on main. Pull requests from forks get no ID token.
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "trust_plan" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values = [
        "repo:${var.github_repository}:pull_request",
        "repo:${var.github_repository}:ref:refs/heads/main",
      ]
    }
  }
}

data "aws_iam_policy_document" "trust_apply" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

# ---------------------------------------------------------------------------
# Plan role: bucket-level reads (no object reads in the backup bucket, which
# holds WAL and base backups), IAM reads on the managed users, roles and the
# provider, and the state objects. Plans run with -lock=false, so no write at
# all.
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "plan" {
  statement {
    sid    = "BucketConfigRead"
    effect = "Allow"
    actions = [
      "s3:GetBucket*",
      "s3:GetAccelerateConfiguration",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
    ]
    resources = [local.backup_bucket_arn, local.state_bucket_arn]
  }

  # The provider refreshes a bucket with HeadBucket, which IAM authorises as
  # ListBucket; without it the backup bucket reads as deleted. Key names only.
  statement {
    sid       = "BucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.backup_bucket_arn, local.state_bucket_arn]
  }

  statement {
    sid       = "StateRead"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [for m in local.planned_modules : "${local.state_bucket_arn}/${m}/terraform.tfstate"]
  }

  statement {
    sid     = "IamRead"
    effect  = "Allow"
    actions = ["iam:Get*", "iam:List*"]
    resources = concat(local.backup_user_arns, [
      local.github_role_arn_pattern,
      aws_iam_openid_connect_provider.github.arn,
      local.probe_role_arn_glob,
      local.probe_boundary_arn,
    ])
  }

  statement {
    sid    = "ProbeRead"
    effect = "Allow"
    actions = [
      "lambda:Get*",
      "lambda:List*",
      "scheduler:GetSchedule",
      "scheduler:ListTagsForResource",
      "logs:ListTagsForResource",
    ]
    resources = [
      local.probe_function_arn,
      local.probe_schedule_arn,
      local.probe_log_group_arn,
      "${local.probe_log_group_arn}:*",
    ]
  }

  # DescribeLogGroups has no resource-level permission.
  statement {
    sid       = "LogGroupsDescribe"
    effect    = "Allow"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
  }
}

resource "aws_iam_role" "plan" {
  name                 = "homelab-github-tofu-plan"
  description          = "tofu plan from GitHub Actions (${var.github_repository}), read-only"
  assume_role_policy   = data.aws_iam_policy_document.trust_plan.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "plan" {
  name   = "tofu-plan"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan.json
}

# ---------------------------------------------------------------------------
# Apply role: create and update bootstrap/aws-backup, nothing that deletes.
# The workflow refuses plans that destroy or replace; those are applied by hand.
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "apply" {
  statement {
    sid    = "BucketConfigRead"
    effect = "Allow"
    actions = [
      "s3:GetBucket*",
      "s3:GetAccelerateConfiguration",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
    ]
    resources = [local.backup_bucket_arn]
  }

  statement {
    sid    = "BucketConfigWrite"
    effect = "Allow"
    actions = [
      "s3:PutBucketTagging",
      "s3:PutBucketVersioning",
      "s3:PutBucketPublicAccessBlock",
      "s3:PutBucketPolicy",
      "s3:PutEncryptionConfiguration",
      "s3:PutLifecycleConfiguration",
    ]
    resources = [local.backup_bucket_arn]
  }

  statement {
    sid    = "UsersWrite"
    effect = "Allow"
    actions = [
      "iam:GetUser",
      "iam:GetUserPolicy",
      "iam:ListUserPolicies",
      "iam:ListAttachedUserPolicies",
      "iam:ListAccessKeys",
      "iam:ListUserTags",
      "iam:CreateUser",
      "iam:TagUser",
      "iam:UntagUser",
      "iam:PutUserPolicy",
      "iam:CreateAccessKey",
    ]
    resources = local.backup_user_arns
  }

  # HeadBucket on the backup bucket, see the plan role.
  statement {
    sid       = "BucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.backup_bucket_arn, local.state_bucket_arn]
  }

  statement {
    sid       = "StateReadWrite"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${local.state_bucket_arn}/bootstrap/aws-backup/terraform.tfstate"]
  }

  # S3-native locking: the lock object is created and then deleted.
  statement {
    sid       = "StateLock"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.state_bucket_arn}/bootstrap/aws-backup/terraform.tfstate.tflock"]
  }

  # bootstrap/outside-probe: create and update, nothing that deletes.
  statement {
    sid    = "ProbeFunctionWrite"
    effect = "Allow"
    actions = [
      "lambda:CreateFunction",
      "lambda:UpdateFunctionCode",
      "lambda:UpdateFunctionConfiguration",
      "lambda:GetFunction*",
      "lambda:ListVersionsByFunction",
      "lambda:GetPolicy",
      "lambda:TagResource",
      "lambda:ListTags",
    ]
    resources = [local.probe_function_arn]
  }

  statement {
    sid    = "ProbeScheduleWrite"
    effect = "Allow"
    actions = [
      "scheduler:CreateSchedule",
      "scheduler:UpdateSchedule",
      "scheduler:GetSchedule",
      "scheduler:TagResource",
      "scheduler:ListTagsForResource",
    ]
    resources = [local.probe_schedule_arn]
  }

  statement {
    sid    = "ProbeLogGroupWrite"
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:PutRetentionPolicy",
      "logs:TagResource",
      "logs:ListTagsForResource",
    ]
    resources = [local.probe_log_group_arn, "${local.probe_log_group_arn}:*"]
  }

  # DescribeLogGroups has no resource-level permission.
  statement {
    sid       = "LogGroupsDescribe"
    effect    = "Allow"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
  }

  # The probe's roles exist only under the boundary: a role or an inline
  # policy without it is refused.
  statement {
    sid    = "ProbeRolesBounded"
    effect = "Allow"
    actions = [
      "iam:CreateRole",
      "iam:PutRolePolicy",
      "iam:PutRolePermissionsBoundary",
    ]
    resources = [local.probe_role_arn_glob]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.probe_boundary_arn]
    }
  }

  statement {
    sid    = "ProbeRolesRead"
    effect = "Allow"
    actions = [
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:TagRole",
      "iam:UpdateAssumeRolePolicy",
    ]
    resources = [local.probe_role_arn_glob]
  }

  statement {
    sid       = "ProbeRolesPass"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [local.probe_role_arn_glob]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com", "scheduler.amazonaws.com"]
    }
  }

  statement {
    sid       = "ProbeStateReadWrite"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${local.state_bucket_arn}/${local.probe_state_key}"]
  }

  statement {
    sid       = "ProbeStateLock"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.state_bucket_arn}/${local.probe_state_key}.tflock"]
  }
}

resource "aws_iam_role" "apply" {
  name                 = "homelab-github-tofu-apply"
  description          = "tofu apply of bootstrap/aws-backup from GitHub Actions (${var.github_repository} main)"
  assume_role_policy   = data.aws_iam_policy_document.trust_apply.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "apply" {
  name   = "tofu-apply-aws-backup"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply.json
}
