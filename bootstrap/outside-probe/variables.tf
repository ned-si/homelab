variable "region" {
  description = "Region of the function and its schedule."
  type        = string
  default     = "eu-central-1"
}

variable "ping_url" {
  description = <<-EOT
    Ping URL of the healthchecks.io check homelab-outside. Set by the tofu
    workflow from the Actions secret OUTSIDE_PROBE_PING_URL (TF_VAR_ping_url),
    by hand from secrets.local.env. Never printed: plans show it as
    (sensitive value).
  EOT
  type        = string
  sensitive   = true
  nullable    = false
  validation {
    condition     = startswith(var.ping_url, "https://hc-ping.com/")
    error_message = "ping_url must be a healthchecks.io ping URL (https://hc-ping.com/...)."
  }
}

variable "state_passphrase" {
  description = <<-EOT
    Passphrase for OpenTofu's client-side state and plan encryption. Read by the
    encryption block in providers.tf, never stored. scripts/tofu.sh sets it from
    TOFU_STATE_PASSPHRASE in secrets.local.env; CI from the Actions secret of the
    same name. Without it the state is unreadable.
  EOT
  type        = string
  sensitive   = true
}
