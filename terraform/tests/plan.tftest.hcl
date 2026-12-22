# The provider is mocked, so the tests plan the subnets without credentials.
mock_provider "oci" {}

variables {
  tenancy_ocid   = "ocid1.tenancy.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  region         = "ap-mumbai-1"
  compartment_id = "ocid1.compartment.oc1..aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  vcn_id         = "ocid1.vcn.oc1.ap-mumbai-1.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  vcn_cidr       = "10.20.0.0/16"
  new_blocks     = ["10.20.0.0/24", "10.20.9.0/24"]
}

run "plans_two_private_subnets" {
  command = plan

  assert {
    condition     = output.block_count == 2
    error_message = "both planned blocks should become subnets."
  }

  assert {
    condition     = output.public_addresses_blocked == true
    error_message = "planned subnets should refuse public addresses by default."
  }

  assert {
    condition     = length(output.created_cidrs) == 2 && contains(output.created_cidrs, "10.20.0.0/24") && contains(output.created_cidrs, "10.20.9.0/24")
    error_message = "the planned subnets should carry the planned blocks."
  }
}

run "accepts_a_public_subnet_when_asked" {
  command = plan

  variables {
    prohibit_public_ip_on_vnic = false
  }

  assert {
    condition     = output.public_addresses_blocked == false
    error_message = "the flag should follow the variable."
  }
}

run "rejects_a_prefix_under_28" {
  command = plan

  variables {
    new_blocks = ["10.20.0.0/31"]
  }

  expect_failures = [var.new_blocks]
}

run "rejects_an_invalid_block" {
  command = plan

  variables {
    new_blocks = ["not-a-block"]
  }

  expect_failures = [var.new_blocks]
}

run "rejects_a_repeated_block" {
  command = plan

  variables {
    new_blocks = ["10.20.0.0/24", "10.20.0.0/24"]
  }

  expect_failures = [var.new_blocks]
}

run "rejects_an_empty_plan" {
  command = plan

  variables {
    new_blocks = []
  }

  expect_failures = [var.new_blocks]
}
