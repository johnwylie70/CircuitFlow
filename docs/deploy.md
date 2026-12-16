# Deploying

## Circuitry cloud

```bash
circuitflow login                                          # Google or Apple, in the browser
circuitflow machine create builds --cpus 2 --sleep 30 --disk 100   # 1/2/4 cores, 2 GB per core; 32 GB + a 100 GB drive at ~/data
circuitflow factory deploy my_factory.py --machine builds
circuitflow fleet deploy fleet.py --machine builds
circuitflow deploy triage.py                               # a webhook flow, as an API
circuitflow open builds                                    # board URL (wakes the machine)
circuitflow machine list                                   # state, size, cost this month
circuitflow machine sleep builds
circuitflow machine wake builds
circuitflow machine resize builds --cpus 4
circuitflow machine disk builds --size 500    # attach a drive (stops the machine; applies on wake)
circuitflow machine shell builds                           # terminal, in Circuitry
circuitflow secrets set builds OPENAI_API_KEY
circuitflow usage                     # account: credits left, breakdown, every machine
circuitflow usage builds              # one machine: spend, rates, included above
```

Machines sleep when there's no work. A ticket moving to Queued, a schedule
firing, or a request arriving wakes them.

Tokens expire after 90 days. List and revoke them in Circuitry
Settings → Circuits → CLI tokens — revoking works even from a browser, without the
device that holds the token.

## In CI

```bash
# on your own machine, once:
circuitflow login                                      # token saved in ~/.circuitflow/credentials.json
circuitflow token                                      # prints it, for saving into CI below
# Treat it like a password: it can deploy machines and spend credits.
# Mint a read-only one instead if the job only checks status:
# Circuitry Settings → Circuits → CLI tokens → Create → Read-only.
export CIRCUITFLOW_TOKEN=...                           # in CI, from your secret store
circuitflow machine list
circuitflow usage
```

## Your cloud account

Every provider follows the same shape:

1. **Sign in** to the provider's CLI (per-provider commands below).
2. **Pick the target** — account/project and region, by flag or by the
   provider CLI's own config. `--dry-run` prints what was resolved.
3. **Dry-run first** — writes the bundle (flow file, generated entrypoint,
   requirements, Dockerfile/provider config, README with the exact
   commands) and changes nothing.
4. **Deploy** — the same command without `--dry-run` runs your provider
   CLI with your sign-in. Scale-to-zero APIs cost nothing asleep.
5. **Clean up** — every result names its cleanup command; run it when done.

Every external deploy result names its cleanup command. Run it when done —
services left running are billed around the clock (scale-to-zero APIs are
the exception: they cost nothing asleep).

### Google Cloud (Cloud Run)

```bash
gcloud auth login                                            # once, in your browser
gcloud config set project my-project                         # or pass --project
circuitflow deploy triage.py --provider gcp --region europe-west2
circuitflow factory deploy my_factory.py --provider gcp --job   # run-once: no idle bill
gcloud run services delete triage-test --region europe-west2 --quiet   # cleanup (or use the printed cleanup)
```

Targets: `--project` (default: gcloud config), `--region` (default: gcloud
config, else `us-central1`), `--service` via `--name`. APIs scale to zero.
A factory as a standing service needs `--min-instances 1` (always-on,
billed) or it sleeps between requests — `--job` runs one pass and stops.

### Azure (Container Apps)

```bash
az login                                                       # once, in your browser
circuitflow deploy triage.py --provider azure --location westeurope
circuitflow deploy triage.py --provider azure --subscription <id> --resource-group my-rg
az containerapp delete --name triage --resource-group triage-rg --yes   # cleanup
az group delete --name triage-rg --yes                                  # if this deploy created the group
```

Targets: `--subscription` (default: az default), `--resource-group`
(default: `<service>-rg`, created if missing), `--environment` (default:
`<service>-env`, created if missing), `--location` (default `eastus`).
APIs scale to zero; factories need `--min-instances 1` to stay up.

### AWS

```bash
aws sso login        # or: aws configure   (a deploy-capable keypair — an SES-only key cannot deploy)
circuitflow deploy triage.py --provider aws --target lambda --region eu-west-2   # SAM: Lambda + HTTP API
circuitflow factory deploy my_factory.py --provider aws --enterprise \
  --execution-role <arn> --task-role <arn> --infrastructure-role <arn>            # ECS Express Mode
sam delete --region eu-west-2                                                    # cleanup (lambda target)
```

Lambda target needs no roles from you (SAM creates the execution role).
ECS Express Mode needs all three IAM role ARNs from your account — without
them the files are written and the missing flags are named, nothing runs.

### Kubernetes (any cluster)

```bash
kubectl config use-context my-cluster
circuitflow deploy triage.py --provider kubernetes --namespace bots \
  --image 123456789012.dkr.ecr.eu-west-2.amazonaws.com/triage:latest
kubectl delete -n bots -f k8s.yaml        # cleanup (written into the bundle)
```

Targets: `--context`, `--namespace`, `--image` (a registry path you pushed
to first — the placeholder image name warns until you pass a real one).
Works on EKS/GKE/AKS/ACK/OKE/OpenShift and local clusters alike.

## Options

| Flag                  | Meaning                                                  |
|-----------------------|----------------------------------------------------------|
| `--provider`          | `circuitry` (default), `aws`, `gcp`, `azure`, `kubernetes` |
| `--target`            | `fastapi` `flask` `django` `starlette` `lambda` `stdlib`   |
| `--region`            | provider region, e.g. `eu-west-1`                        |
| `--network`           | `public` (default) or `private` (no public endpoint)     |
| `--project`           | GCP project (default: gcloud config)                    |
| `--subscription`      | Azure subscription (default: az default)                |
| `--resource-group`    | Azure resource group (default: `<name>-rg`)             |
| `--environment`       | Azure Container Apps environment                        |
| `--image`             | registry image path, e.g. ECR/GAR/ACR                    |
| `--min-instances`     | warm instances (0 = scale to zero; factories need 1)     |
| `--job`               | run-once job instead of a standing service              |
| `--context`           | kubectl context                                          |
| `--execution-role` etc. | AWS ECS Express IAM role ARNs                         |
| `--enterprise`        | image to your registry + config files for review         |
| `--offline`           | bundle image tarballs + chart; no network needed         |
| `--machine`           | Circuitry cloud machine to deploy onto                   |
| `--cpus`, `--sleep`   | machine size and idle minutes before sleep               |

## Environment

| Variable                       | Meaning                          |
|--------------------------------|----------------------------------|
| `CIRCUITFLOW_TOKEN`            | sign-in token (CI, headless)     |
| `AWS_PROFILE`                  | AWS sign-in to use               |
| `GOOGLE_APPLICATION_CREDENTIALS` | GCP sign-in file               |
| `AZURE_SUBSCRIPTION_ID`        | Azure subscription to deploy into |
