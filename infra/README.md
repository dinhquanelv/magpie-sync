# Deployment on AWS

`template.yaml` creates everything except the API key: an ECR repository, an ECS Fargate task, a daily
EventBridge schedule, a private CloudWatch log group and an S3 bucket whose `logs/` prefix is public.
The schedule starts disabled.

Run the commands from the repository root, in one zsh or bash session on macOS.

## Deploy

```sh
# 1. Settings
export AWS_PROFILE=magpie AWS_REGION=ap-south-1
TAG=$(git rev-parse --short HEAD)
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true \
  --query 'Vpcs[0].VpcId' --output text)
SUBNETS=$(aws ec2 describe-subnets \
  --filters Name=vpc-id,Values="$VPC" Name=default-for-az,Values=true \
  --query "join(',', Subnets[].SubnetId)" --output text)
output() {
  aws cloudformation describe-stacks --stack-name magpie-sync \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

# 2. Stack, with the schedule disabled
aws cloudformation deploy --stack-name magpie-sync --template-file infra/template.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides VpcId="$VPC" SubnetIds="$SUBNETS" ImageTag="$TAG"
```

```sh
# 3. API key: typed hidden, and sent through stdin to stay out of the shell history
printf 'OpenAI key: '; read -rs KEY; echo
printf '%s' "$KEY" | aws ssm put-parameter --name /magpie/api-key \
  --type SecureString --value file:///dev/stdin >/dev/null && echo OK
unset KEY
```

To replace the key later, add `--overwrite`.

```sh
# 4. Image
REPO=$(output RepositoryUri)
aws ecr get-login-password | docker login --username AWS --password-stdin "${REPO%%/*}"
docker build --platform linux/arm64 --provenance=false -t "$REPO:$TAG" .
docker push "$REPO:$TAG"
```

For a new version, set `TAG` again, repeat step 4, then step 2.

## Verify

```sh
# 5. Run the task; do this twice. The exit code must be 0, and the second run mostly skipped
NETWORK="awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$(output SecurityGroupId)],assignPublicIp=ENABLED}"
TASK=$(aws ecs run-task --cluster magpie-sync --task-definition magpie-sync \
  --launch-type FARGATE --platform-version 1.4.0 --network-configuration "$NETWORK" \
  --query 'tasks[0].taskArn' --output text)
aws ecs wait tasks-stopped --cluster magpie-sync --tasks "$TASK"
aws ecs describe-tasks --cluster magpie-sync --tasks "$TASK" \
  --query 'tasks[0].{exit:containers[0].exitCode,reason:stoppedReason}'

# 6. The log is public (200), the bucket listing is not (403)
URL=$(output LogUrl); echo "$URL"
curl -s "$URL"
curl -s -o /dev/null -w '%{http_code}\n' "$URL"
curl -s -o /dev/null -w '%{http_code}\n' "${URL%logs/latest.log}"

# 7. Test the schedule itself: run it once, 10 minutes from now
aws cloudformation deploy --stack-name magpie-sync --template-file infra/template.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ScheduleState=ENABLED \
  "ScheduleExpression=at($(date -u -v+10M +%Y-%m-%dT%H:%M:%S))"
# Must print NONE, or the schedule deletes itself after the run
aws scheduler get-schedule --group-name magpie-sync --name magpie-sync-daily \
  --query ActionAfterCompletion --output text
# After that time: a new dated log must exist
aws s3 ls "s3://$(output BucketName)/logs/"

# 8. Turn on the daily schedule, 02:00 UTC
aws cloudformation deploy --stack-name magpie-sync --template-file infra/template.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides ScheduleState=ENABLED \
  'ScheduleExpression=cron(0 2 * * ? *)'
```

If step 7 does not print `NONE`, run step 8 with `ScheduleState=DISABLED` before the test time.

## Delete

This also erases the public logs and the images. The OpenAI vector store is not touched.

```sh
aws s3 rm "s3://$(output BucketName)" --recursive
aws cloudformation delete-stack --stack-name magpie-sync
aws cloudformation wait stack-delete-complete --stack-name magpie-sync
aws ssm delete-parameter --name /magpie/api-key
```
