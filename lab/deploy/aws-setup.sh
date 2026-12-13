#!/usr/bin/env bash
# One-time AWS setup for the lab. Run in AWS CloudShell (Ohio, us-east-2),
# signed in as the account owner:  bash aws-setup.sh
#
# Creates:
#   - a private S3 bucket for price history, insider events and the ledger
#     (public access blocked, versioned so a bad write can be undone);
#   - read/write access to that bucket for the EC2 server, through its
#     instance role (no keys on the server);
#   - a read-only user that can fetch only lab/ledger/* (for Claude's weekly
#     run). Its access key is printed once at the end.
# Safe to run again: existing pieces are reused.
set -euo pipefail

REGION="${REGION:-us-east-2}"
INSTANCE_NAME="${INSTANCE_NAME:-howardcrow-ec2-ubuntu}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
BUCKET="${BUCKET:-blackumber-lab-$ACCOUNT}"
ROLE="blackumber-lab-ec2"
READER="blackumber-lab-reader"

echo "Bucket: $BUCKET ($REGION)"
if ! aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
fi
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled

RW_POLICY=$(cat <<JSON
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:ListBucket"],"Resource":"arn:aws:s3:::$BUCKET"},
 {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::$BUCKET/lab/*"}]}
JSON
)

# The server's instance role: reuse the one it has, or create one.
INSTANCE_ID="$(aws ec2 describe-instances --region "$REGION" \
  --filters "Name=tag:Name,Values=$INSTANCE_NAME" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[ "$INSTANCE_ID" != "None" ] || { echo "No running instance named $INSTANCE_NAME in $REGION"; exit 1; }
PROFILE_ARN="$(aws ec2 describe-instances --region "$REGION" --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text)"

if [ "$PROFILE_ARN" = "None" ]; then
  aws iam get-role --role-name "$ROLE" >/dev/null 2>&1 || aws iam create-role --role-name "$ROLE" \
    --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam get-instance-profile --instance-profile-name "$ROLE" >/dev/null 2>&1 || {
    aws iam create-instance-profile --instance-profile-name "$ROLE" >/dev/null
    aws iam add-role-to-instance-profile --instance-profile-name "$ROLE" --role-name "$ROLE"
    sleep 10
  }
  aws ec2 associate-iam-instance-profile --region "$REGION" --instance-id "$INSTANCE_ID" \
    --iam-instance-profile Name="$ROLE" >/dev/null
  TARGET_ROLE="$ROLE"
else
  PROFILE_NAME="${PROFILE_ARN##*/}"
  TARGET_ROLE="$(aws iam get-instance-profile --instance-profile-name "$PROFILE_NAME" \
    --query 'InstanceProfile.Roles[0].RoleName' --output text)"
fi
aws iam put-role-policy --role-name "$TARGET_ROLE" --policy-name blackumber-lab-s3 --policy-document "$RW_POLICY"
echo "Server role $TARGET_ROLE can read and write s3://$BUCKET/lab/"

# Read-only user for the weekly Claude run: the ledger and nothing else.
aws iam get-user --user-name "$READER" >/dev/null 2>&1 || aws iam create-user --user-name "$READER" >/dev/null
aws iam put-user-policy --user-name "$READER" --policy-name ledger-read --policy-document "$(cat <<JSON
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetObject"],"Resource":"arn:aws:s3:::$BUCKET/lab/ledger/*"}]}
JSON
)"
if [ "$(aws iam list-access-keys --user-name "$READER" --query 'length(AccessKeyMetadata)' --output text)" = "0" ]; then
  echo
  echo "Read-only key for Claude's weekly run (shown once; add both to the Claude environment's variables):"
  aws iam create-access-key --user-name "$READER" \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text | \
    awk '{print "  LAB_READER_KEY_ID=" $1 "\n  LAB_READER_SECRET=" $2}'
fi
echo
echo "Done. On the server: sudo LAB_S3_BUCKET=$BUCKET bash install-lab.sh"
