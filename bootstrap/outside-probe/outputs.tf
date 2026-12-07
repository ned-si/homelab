output "function_name" {
  description = "The outside probe's Lambda function."
  value       = aws_lambda_function.probe.function_name
}

output "schedule_name" {
  description = "The EventBridge Scheduler schedule that invokes it every 5 minutes."
  value       = aws_scheduler_schedule.probe.name
}
