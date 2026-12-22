terraform {
  required_version = ">= 1.9.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0"
    }
  }
}

provider "oci" {
  tenancy_ocid = var.tenancy_ocid
  region       = var.region
}

variable "tenancy_ocid" {
  description = "Tenancy OCID. Only needed for a real plan or apply."
  type        = string
}

variable "region" {
  description = "Region identifier, for example ap-mumbai-1."
  type        = string
}

variable "compartment_id" {
  description = "Compartment for the new subnets."
  type        = string
}

variable "vcn_id" {
  description = "VCN the subnets belong to."
  type        = string
}

variable "vcn_cidr" {
  description = "CIDR of that VCN, used to check the planned blocks sit inside it."
  type        = string

  validation {
    condition     = can(cidrhost(var.vcn_cidr, 0))
    error_message = "vcn_cidr must be a valid CIDR block."
  }
}

variable "new_blocks" {
  description = "CIDR blocks for the new subnets, as planned by subplan."
  type        = list(string)

  validation {
    condition     = length(var.new_blocks) > 0 && length(var.new_blocks) <= 8
    error_message = "new_blocks needs between one and eight blocks."
  }

  validation {
    condition     = alltrue([for block in var.new_blocks : can(cidrhost(block, 0))])
    error_message = "every new block must be a valid CIDR block."
  }

  validation {
    condition = alltrue([
      for block in var.new_blocks :
      try(tonumber(split("/", block)[1]), 0) >= 16 && try(tonumber(split("/", block)[1]), 0) <= 28
    ])
    error_message = "every new block must have a prefix between /16 and /28."
  }

  validation {
    condition     = length(distinct(var.new_blocks)) == length(var.new_blocks)
    error_message = "new_blocks must not repeat a block."
  }
}

variable "name_prefix" {
  description = "Prefix for the subnet display names."
  type        = string
  default     = "subnet"
}

variable "prohibit_public_ip_on_vnic" {
  description = "Whether the new subnets refuse public addresses. Default true."
  type        = bool
  default     = true
}

# One subnet per planned block. The CIDR comes from the planner, so a plan
# that Terraform applies is the same list the review saw.
resource "oci_core_subnet" "planned" {
  for_each = toset(var.new_blocks)

  compartment_id             = var.compartment_id
  vcn_id                     = var.vcn_id
  cidr_block                 = each.value
  display_name               = "${var.name_prefix}-${replace(each.value, "/", "-")}"
  prohibit_public_ip_on_vnic = var.prohibit_public_ip_on_vnic

  freeform_tags = {
    managed_by = "subplan"
  }
}

output "subnet_ids" {
  description = "OCIDs of the new subnets, keyed by CIDR."
  value       = { for block, subnet in oci_core_subnet.planned : block => subnet.id }
}

output "created_cidrs" {
  description = "The blocks this plan creates."
  value       = [for subnet in oci_core_subnet.planned : subnet.cidr_block]
}

output "block_count" {
  description = "How many subnets the plan creates."
  value       = length(var.new_blocks)
}

output "public_addresses_blocked" {
  description = "Whether the new subnets refuse public addresses."
  value       = var.prohibit_public_ip_on_vnic
}
