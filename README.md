# ReceiptFlow

[![CI/CD](https://github.com/Mohannadx101/receiptflow/actions/workflows/pipeline.yml/badge.svg)](https://github.com/Mohannadx101/receiptflow/actions/workflows/pipeline.yml)

Snap a photo of a receipt and ReceiptFlow reads the store, date and total, files it under a category and keeps a running monthly tally of your spending. It runs entirely on serverless AWS services, is defined as code, and deploys with one command.

Built as the Cloud Computing course project (Fall 2026) at Future University in Egypt.



https://github.com/user-attachments/assets/b34952c1-346d-4c6a-863e-891586151f51


## Architecture

![Architecture](docs/architecture.png)

1. The user signs in with **Amazon Cognito**. Every API call carries the Cognito token, which **API Gateway** checks before any code runs.
2. The web app asks the API for a **presigned upload** and sends the photo straight to a private **S3** bucket. Image bytes never pass through the API.
3. S3 puts an event on an **SQS** queue. The **Processor Lambda** checks the file, detects duplicates by image hash, and calls **Amazon Textract** (AnalyzeExpense, with a plain-OCR fallback for Arabic receipts).
4. The result is saved to **DynamoDB** as *Checked* or *Needs review* (any key field under 85% confidence). Receipts that fail three times are marked *Failed* and land in a **dead-letter queue**, which triggers a **CloudWatch** alarm and an email through **SNS**.
5. On the 1st of each month, **EventBridge Scheduler** runs the **Report Lambda**, which emails every user last month's summary through **Amazon SES**.
6. The React app is served from a private S3 bucket through **CloudFront** over HTTPS.

## Features

- Upload from the phone camera or a file (JPG, PNG, PDF up to 5 MB)
- Automatic extraction of store, date, total, subtotal, tax and line items
- Auto-categorization (Groceries, Food, Transport, Pharmacy, Shopping, Other), editable by the user
- Confidence check: unclear receipts are flagged for review instead of trusted blindly
- Duplicate detection: the same photo is never counted twice, and never sent to Textract twice
- Arabic receipts: fallback parser for totals like "الإجمالي" and Arabic-Indic digits
- Monthly dashboard: total, change vs last month, spending by category (amounts in different currencies are shown separately, never added together)
- Monthly summary email
- Monitoring dashboard and alarms

## AWS services

| Service | Used for |
| --- | --- |
| Amazon S3 | Receipt images (private, encrypted) and the website files |
| Amazon CloudFront | Serves the website over HTTPS with security headers |
| Amazon Cognito | Sign-up, email verification, sign-in |
| Amazon API Gateway (HTTP API) | REST API with a Cognito JWT authorizer and throttling |
| AWS Lambda (Python 3.14, arm64) | API, receipt processor, monthly report |
| Amazon SQS | Upload queue with retries and a dead-letter queue |
| Amazon Textract | AnalyzeExpense for receipts, DetectDocumentText as fallback |
| Amazon DynamoDB | Receipts, duplicate markers and upload quotas (single-table design) |
| Amazon EventBridge Scheduler | Monthly report trigger |
| Amazon SES | Monthly summary email |
| Amazon CloudWatch + SNS | Logs, custom metrics, dashboard, alarms, alert emails |
| AWS IAM | One least-privilege role per function; keyless GitHub deploys via OIDC |
| AWS SAM / CloudFormation | The whole stack as code |

## Security

- **Per-user isolation:** the user ID always comes from the verified token, never from the request. Every database key and S3 path starts with it, and asking for another user's receipt returns "not found".
- **Least privilege:** each Lambda has its own role. The processor can only read the receipts bucket, call two Textract actions and write to the table. The API can't call Textract or delete anything. The report can only query one index, list users and send from one address.
- **Private storage:** both buckets block all public access. Images are only reachable through 5-minute presigned URLs; the website only through CloudFront (Origin Access Control).
- **Input checks:** S3 enforces the 5 MB limit in the presigned upload policy, and the processor checks the file's real content, not just its extension.
- **Abuse limits:** API throttling (10 requests/s), 50 uploads per user per day, and an app-wide cap of 200 receipts read per day, so the Textract bill has a hard ceiling (about $2.30/day) however many accounts exist. Hitting the cap emails an alert.
- **No stored keys:** GitHub Actions deploys through an OIDC role that only approved deploys from the `production` environment of this repository can assume.
- **CORS** is locked to the website's domain.

## Cost

Textract is almost the whole bill, at about $0.01 per receipt. Everything else stays at cents or inside the free tier at this scale, and nothing runs when nobody uses the app.

| Usage | Receipts / month | Approx. cost / month |
| --- | --- | --- |
| Development and demo | ~200 | ~$0–2 |
| 100 users, 30 receipts each | 3,000 | ~$31 |
| 1,000 users, 30 receipts each | 30,000 | ~$305 |

Duplicate detection, the per-user upload limit and the app-wide daily cap keep Textract costs from being run up.

## Run it yourself

You need an AWS account, the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html), the [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Python 3.14 and Node.js 22+.

```bash
git clone https://github.com/Mohannadx101/receiptflow.git && cd receiptflow
sam build && sam deploy --guided        # stack name: receiptflow, region: eu-west-3, AlertEmail: your email
./scripts/deploy_frontend.sh            # prints the website URL
```

Confirm the two emails AWS sends you (SNS alerts and SES sender verification). New SES accounts can only email verified addresses.

Local development of the web app:

```bash
./scripts/write_config.sh frontend/public/config.json
cd frontend && npm install && npm run dev    # http://localhost:5173
```

Send the monthly report on demand:

```bash
aws lambda invoke --function-name receiptflow-report --cli-binary-format raw-in-base64-out \
  --payload '{"month":"2026-11"}' out.json
```

## Tests

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q tests      # parser, upload checks, full processor flow, API, monthly report
cfn-lint template.yaml
```

AWS services are faked with [moto](https://github.com/getmoto/moto), so the tests run offline in a few seconds.

## Project structure

```
template.yaml               every AWS resource (SAM)
functions/processor/        SQS -> Textract -> DynamoDB, parsing and categories
functions/api/              REST API: uploads, receipts, edits, monthly summary
functions/report/           monthly summary email
frontend/                   React + TypeScript web app (Vite)
infra/github-oidc.yaml      keyless deploy role for GitHub Actions
scripts/                    website deploy, config, CLI test client
tests/                      pytest suite
.github/workflows/          CI/CD pipeline
```

## Author

Mohannad Abdallah
