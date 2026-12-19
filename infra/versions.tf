terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }

  # State lives in a Cloud Storage bucket made once by hand (docs/architecture.md,
  # "Deployment"); its name is passed at init: terraform init -backend-config="bucket=...".
  # The state holds no secrets: the database URL is added to Secret Manager outside Terraform.
  backend "gcs" {
    prefix = "mtg_deckbuilder"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Budgets are billed to a project, not to whoever runs Terraform.
  user_project_override = true
  billing_project       = var.project_id
}
