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

```bash
circuitflow deploy triage.py --provider gcp --region europe-west2
circuitflow deploy triage.py --provider aws --region eu-west-1
circuitflow deploy triage.py --provider azure --region westeurope
circuitflow deploy triage.py --provider kubernetes --namespace bots
circuitflow factory deploy my_factory.py --provider aws --enterprise
circuitflow fleet deploy fleet.py --provider gcp --enterprise
```

Sign in to your provider first (`aws sso login`, `gcloud auth login`,
`az login`). Deploy builds the image and writes the provider's config
(Dockerfile, Terraform, Helm values) into the bundle for you to review;
`--dry-run` prints everything and changes nothing.

```bash
circuitflow deploy triage.py --provider gcp --dry-run
```

## Options

| Flag                  | Meaning                                                  |
|-----------------------|----------------------------------------------------------|
| `--provider`          | `circuitry` (default), `aws`, `gcp`, `azure`, `kubernetes` |
| `--target`            | `fastapi` `flask` `django` `starlette` `lambda` `stdlib`   |
| `--region`            | provider region, e.g. `eu-west-1`                        |
| `--network`           | `public` (default) or `private` (no public endpoint)     |
| `--enterprise`        | image to your registry + Terraform/Helm config to review |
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
