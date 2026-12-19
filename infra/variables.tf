variable "project_id" {
  description = "Google Cloud project ID that hosts the API."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry. us-east4 (Virginia) sits next to Supabase's us-east-1 and is a Tier 1 (cheapest) region."
  type        = string
  default     = "us-east4"
}

variable "billing_account" {
  description = "Billing account ID (XXXXXX-XXXXXX-XXXXXX) for the budget alert. Not a secret."
  type        = string
}

variable "monthly_budget_usd" {
  description = "Budget alert amount. Emails at 50%, 90% and 100%. An alert, not a cap."
  type        = number
  default     = 5
}

variable "supabase_url" {
  description = "Supabase project URL, for checking sign-in tokens. Public, not a secret."
  type        = string
}

variable "github_repository" {
  description = "owner/name of the repository allowed to deploy."
  type        = string
  default     = "dwtang612/mtg_deckbuilder"
}

variable "github_repository_id" {
  description = "Numeric GitHub repository ID. Matching on the ID, not just the name, means a repository later created under a reused name cannot deploy."
  type        = string
  default     = "1236167446"
}
