# GitLab Prometheus and server monitoring

The `server_infra` Grafana can query GitLab's existing Prometheus when both run
on the same host. To enable the connection, set the following in a GitLab
inventory or `--vars` file:

```yaml
gitlab_service_prometheus_publish: true
gitlab_service_prometheus_host_port: 19090
```

Use the same port for `monitoring_gitlab_prometheus_port` in `server_infra`.
The GitLab configurator replaces `group_vars/all/config.yml`, so reapply manual
settings after running it. The setting is disabled by default in the role.

Deploy the GitLab service with `./scripts/deploy.py --host HOST --tags service`
and then deploy monitoring with `./scripts/deploy-monitoring --host USER@HOST`
from the `server_infra` repository. GitLab service deployment stops and
recreates the container, interrupting service; schedule a maintenance window.
Do not use the volume recreation option for this change.

This changes Prometheus to listen on `0.0.0.0:9090` inside the GitLab container
and publishes the port only on `127.0.0.1` on the host. It is also reachable by
peers on GitLab's container network, and host-local users/processes can access
the published port. Prometheus has no authentication configured here. Only use
this on a trusted host and network; do not expose the port publicly. Use a
restricted authenticated proxy or a different isolation design if local users
or container peers are untrusted.

After deploying, check on the host:

```bash
sudo -iu gitlab podman port gitlab 9090
curl -fsS http://127.0.0.1:19090/-/ready
```

Then check the **GitLab Prometheus** datasource in Grafana and open **GitLab
monitoring**. If the datasource is unavailable, verify the host port, the
container network and Grafana's network namespace before changing firewall or
proxy settings. A green datasource only confirms connectivity, not that every
scrape target is healthy. This dashboard doesn't create alerts or change
GitLab's alerting. Disabling publishing requires redeploying GitLab; the Grafana
datasource and dashboard will remain but show no Prometheus data.
