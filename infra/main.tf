# The API on Google Cloud Run, its image registry, its secret, the keyless deploy path from
# GitHub Actions, and a budget alert. Walkthrough: docs/architecture.md, "Deployment".
# Google requires hyphens, not underscores, in most of these resource names.

locals {
  service_name = "mtg-api"
  services = [
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudresourcemanager.googleapis.com",
  ]
}

resource "google_project_service" "enabled" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

# ---------------------------------------------------------------------------------------
# Image registry. Keeps the 5 newest images: the free allowance is 0.5 GB a month.
# ---------------------------------------------------------------------------------------
resource "google_artifact_registry_repository" "images" {
  repository_id = "mtg-images"
  location      = var.region
  format        = "DOCKER"
  description   = "API container images, pushed by the deploy workflow"

  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-newest-5"
    action = "KEEP"
    most_recent_versions {
      keep_count = 5
    }
  }
  cleanup_policies {
    id     = "delete-the-rest"
    action = "DELETE"
    condition {
      tag_state = "ANY"
    }
  }

  depends_on = [google_project_service.enabled]
}

# ---------------------------------------------------------------------------------------
# The database URL (restricted mtg_app login). Terraform makes the empty secret; the value
# is added by hand with gcloud, so it never enters Terraform state, the repo, or a workflow.
# ---------------------------------------------------------------------------------------
resource "google_secret_manager_secret" "database_url" {
  secret_id = "mtg_database_url"
  replication {
    auto {}
  }
  depends_on = [google_project_service.enabled]
}

# ---------------------------------------------------------------------------------------
# Who the API runs as: may read its one secret and nothing else in the project.
# ---------------------------------------------------------------------------------------
resource "google_service_account" "runtime" {
  account_id   = "mtg-api-runtime"
  display_name = "MTG API (Cloud Run runtime)"
}

resource "google_secret_manager_secret_iam_member" "runtime_reads_database_url" {
  secret_id = google_secret_manager_secret.database_url.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

# ---------------------------------------------------------------------------------------
# The service.
# ---------------------------------------------------------------------------------------
resource "google_cloud_run_v2_service" "api" {
  name     = local.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.runtime.email

    # /deck/suggest can make 8 Claude calls of up to 2 minutes each, plus an audit.
    timeout = "1200s"

    scaling {
      min_instance_count = 0 # sleeps when idle: free, at the cost of a few seconds' wake-up
      # One copy only: the rate limiter and audit cache live in memory (app/api/limits.py).
      # More copies would each count separately. Raise only after moving them to a shared store.
      max_instance_count = 1
    }
    max_instance_request_concurrency = 40 # uvicorn's thread pool; DB pool is 5 connections

    containers {
      # Placeholder for the first apply; every deploy after that sets the real image
      # (see lifecycle below), so Terraform never rolls the service back.
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = true # billed only while handling requests
        startup_cpu_boost = true
      }

      env {
        name  = "REQUIRE_HTTPS"
        value = "true"
      }
      env {
        name  = "TRUSTED_CLIENT_IP_HEADER"
        value = "x-forwarded-for" # Google appends the real client IP last
      }
      env {
        name  = "SUPABASE_URL"
        value = var.supabase_url
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.database_url.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      template[0].containers[0].image, # owned by the deploy workflow
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.enabled,
    google_secret_manager_secret_iam_member.runtime_reads_database_url,
  ]
}

# A public API: anyone may call it. The app itself enforces keys, sign-in and rate limits.
resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ---------------------------------------------------------------------------------------
# Keyless deploys: GitHub Actions proves who it is with a short-lived OIDC token, and only
# pushes to main of this one repository may act as the deployer. No key file exists.
# ---------------------------------------------------------------------------------------
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.enabled]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "GitHub Actions OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  # Tokens from any other repository or branch are refused before any role is considered.
  attribute_condition = "assertion.repository_id == '${var.github_repository_id}' && assertion.ref == 'refs/heads/main'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "deployer" {
  account_id   = "mtg-deployer"
  display_name = "MTG API deployer (GitHub Actions)"
}

resource "google_service_account_iam_member" "github_acts_as_deployer" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

# The deployer may push images to this one registry, update this one service, and attach
# the runtime account to it. It cannot read the secret, change IAM, or touch anything else.
resource "google_artifact_registry_repository_iam_member" "deployer_pushes" {
  repository = google_artifact_registry_repository.images.name
  location   = google_artifact_registry_repository.images.location
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.deployer.member
}

resource "google_cloud_run_v2_service_iam_member" "deployer_updates" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.developer"
  member   = google_service_account.deployer.member
}

resource "google_service_account_iam_member" "deployer_uses_runtime" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.deployer.member
}

# ---------------------------------------------------------------------------------------
# Budget alert: emails the billing account's admins. Google has no hard spending cap.
# ---------------------------------------------------------------------------------------
data "google_project" "this" {}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "mtg_deckbuilder monthly"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.monthly_budget_usd)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }

  depends_on = [google_project_service.enabled]
}
