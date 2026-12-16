# Test fixture for WA Review. Deliberately misconfigured. Never apply this.
terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

resource "aws_s3_bucket" "uploads" {
  bucket = "example-fixture-uploads"
}

resource "aws_security_group" "web" {
  name        = "example-fixture-web"
  description = "Fixture security group"

  ingress {
    description = "SSH from anywhere"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_instance" "main" {
  identifier          = "example-fixture-db"
  engine              = "mysql"
  instance_class      = "db.t3.micro"
  allocated_storage   = 20
  username            = "admin"
  manage_master_user_password = true
  skip_final_snapshot = true
  publicly_accessible = true
  storage_encrypted   = false
  multi_az            = false
  backup_retention_period = 0
}
