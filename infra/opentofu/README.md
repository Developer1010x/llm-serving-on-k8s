# GPU host — OpenTofu

One G-class instance, a security group scoped to a single IP, an IAM instance profile, and an S3
bucket for results. Written by hand; this is existing daily OpenTofu skill pointed at AWS.

## Prerequisite that will bite — check this in week 2, not week 14

A low-usage AWS account frequently has a **zero vCPU quota for "Running On-Demand G and VT
instances"**. Raising it is a support case measured in days, occasionally longer. Request it early.

- [ ] G-instance vCPU quota confirmed non-zero, or a quota case ID recorded here
- [ ] Billing budget and alarm configured before the first `tofu apply`

## Discipline

`make gpu-down` is not optional, and an empty `tofu plan` after destroy is an acceptance criterion,
not a habit. The two ways to lose money here are an instance left running overnight and a quota
denial forcing a rushed provider switch — both are addressed above rather than by remembering.

_Module not yet written._
