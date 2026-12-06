variable "name" {
  description = "Feed name: function petit-paris-<name>, writes live/<name>/* only."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*$", var.name))
    error_message = "name must be lowercase kebab-case."
  }
}

variable "description" {
  type    = string
  default = ""
}

variable "package" {
  description = "Path to the deployment zip (a wheel built by `uv build`)."
  type        = string
}

variable "handler" {
  description = "module.function, e.g. velib_feed.handler.handler."
  type        = string
}

variable "schedule" {
  description = "EventBridge Scheduler expression, e.g. rate(1 minute)."
  type        = string
}

variable "bucket" {
  type = string
}

variable "bucket_arn" {
  type = string
}

variable "environment" {
  description = "Extra environment variables (BUCKET and PREFIX are always set)."
  type        = map(string)
  default     = {}
}

variable "memory_mb" {
  type    = number
  default = 128
}

variable "timeout_s" {
  type    = number
  default = 30
}

variable "reserved_concurrency" {
  description = "Set to 1 for read-modify-write feeds so two runs never overlap. null = unreserved."
  type        = number
  default     = null
}

variable "alarm_topic_arn" {
  description = "SNS topic notified when the error alarm changes state."
  type        = string
}

variable "alarm_errors" {
  description = "Alarm when the function has at least this many errors in alarm_period_s."
  type        = number
  default     = 3
}

variable "alarm_period_s" {
  type    = number
  default = 600
}
