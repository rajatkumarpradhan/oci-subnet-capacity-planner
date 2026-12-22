.PHONY: test plan fmt tf-init tf-test check

test:
	python3 -m unittest discover -s tests -t . -v

plan:
	python3 -m subplan.cli samples/inventory.json --new-prefix-length 24 --new-count 3

fmt:
	cd terraform && terraform fmt -check -recursive .

tf-init:
	cd terraform && terraform init -backend=false -input=false

tf-test: tf-init
	cd terraform && terraform test

check: test plan tf-test
