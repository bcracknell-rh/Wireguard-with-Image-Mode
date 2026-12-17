# RHEL 10 WireGuard bastion on AWS

The Ansible runner connects over WireGuard to the bastion at `10.77.0.1` and uses OpenSSH `ProxyJump` to reach private EC2 instances. The bastion's SSH server opens a separate TCP connection to each permitted target. The targets see the bastion's private VPC IP as the source and authenticate the runner's target SSH key. Keep EC2 source/destination checking enabled. The example needs no IP forwarding, NAT rules, or VPC route for the WireGuard subnet. [AWS EC2 infrastructure security](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/infrastructure-security.html)

Red Hat lists WireGuard as a Technology Preview in RHEL 10.2. [RHEL 10.2 release notes](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/10.2_release_notes/technology-preview-features)

## 1. Set up the VPC and security groups

Use a public subnet with a default route to an internet gateway and give the bastion an Elastic IP. Put the managed instances in private subnets without public IPs. This example assumes one VPC, targets at `10.20.10.11` and `10.20.10.12`, and a separate, non-overlapping WireGuard range `10.77.0.0/24`. Substitute your actual addresses throughout.

| Security group | Direction | Rule |
| --- | --- | --- |
| Bastion | Inbound | UDP 51820 from the runner and operator public egress CIDRs, ideally individual IPv4 /32s |
| Bastion | Inbound, bootstrap only | TCP 22 from the operator's public IPv4 /32 |
| Bastion | Outbound | TCP 22 to the target security group and HTTPS to the registry or other services the instance needs |
| Targets | Inbound | TCP 22 from the bastion security group |

Launch with IMDSv2 required. Give each private target an SSH account, install the runner's **target SSH public key** there, and make Python available for standard Ansible modules. [AWS security group rules](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html), [IMDSv2 launch settings](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configuring-IMDS-new-instances.html)

## 2. Build the image and launch it

The [Containerfile](Containerfile) uses the pinned RHEL 10 AWS base image `registry.redhat.io/rhel10/rhel-bootc-aws:1797440440`. Build on a RHEL host with access to RHEL BaseOS and AppStream, then create an AMI from the resulting bastion image. Use an EC2 instance type that matches the build architecture.

Run the registry logins, image build, and push as your regular user. The commands share a persistent auth file in your home directory.

```bash
image=quay.io/YOUR_NAMESPACE/rhel10-wg-bootc-bastion:v1
base_image=registry.redhat.io/rhel10/rhel-bootc-aws:1797440440
authfile="$HOME/.config/containers/auth.json"
podman login --authfile "$authfile" registry.redhat.io
podman login --authfile "$authfile" quay.io
podman build --authfile "$authfile" -t "$image" .
podman push --authfile "$authfile" "$image"
```

If DNF reports no enabled repositories during the build, use a registered RHEL 10 build host with access to BaseOS and AppStream and Red Hat's Podman package, or use your organization's authorized RHEL RPM mirror. Registry authentication grants access to the OCI image. The package installation also needs access to RPM repositories inside the build. [How Podman passes RHEL subscriptions into containers](https://access.redhat.com/kb/7001758)

If the AWS base pull returns an authorization error after login, test it directly as the same user with `podman pull --authfile "$authfile" "$base_image"`. [Podman registry authentication options](https://docs.podman.io/en/stable/markdown/podman-build.1.html), [Red Hat registry authentication troubleshooting](https://access.redhat.com/kb/3560571)

Use a private OCI repository. To create a reusable AMI, prepare a private S3 bucket in the deployment Region, the AWS `vmimport` service role, and an AWS CLI profile available to the builder. Check the built image's RHEL minor release against the AWS VM Import/Export support table before importing. [Red Hat bootc image builder](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_image_mode_for_rhel_to_build_deploy_and_manage_operating_systems/creating-bootc-compatible-base-disk-images-by-using-bootc-image-builder), [AWS VM Import/Export requirements](https://docs.aws.amazon.com/vm-import/latest/userguide/prerequisites.html)

The AMI builder needs root access. Pull the pushed image into rootful Podman storage before running the builder.

```bash
sudo podman pull --authfile "$authfile" "$image"
sudo podman run --authfile "$authfile" --rm --privileged \
  --security-opt label=type:unconfined_t \
  -v /var/lib/containers/storage:/var/lib/containers/storage \
  -v "$HOME/.aws:/root/.aws:ro" \
  --env AWS_PROFILE=default \
  registry.redhat.io/rhel10/bootc-image-builder:latest \
  --type ami \
  --aws-ami-name rhel10-wireguard-bastion-poc \
  --aws-bucket YOUR_PRIVATE_IMPORT_BUCKET \
  --aws-region YOUR_AWS_REGION \
  "$image"
```

Launch from the resulting AMI with the bastion security group. Supply the following as EC2 user data, substituting your **operator SSH public key**. Keep private keys in their respective machines or credential stores. [RHEL cloud-init documentation](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/configuring_and_managing_cloud-init_for_rhel/index)

```yaml
#cloud-config
disable_root: true
ssh_pwauth: false
users:
  - name: poc-admin
    lock_passwd: true
    sudo: 'ALL=(ALL) NOPASSWD:ALL'
    ssh_authorized_keys:
      - ssh-ed25519 REPLACE_WITH_OPERATOR_PUBLIC_KEY
```

If VM Import/Export rejects the RHEL version, Red Hat also documents deploying your bootc image onto a fresh RHEL EC2 instance with `system-reinstall-bootc`. That path starts with a package-mode RHEL instance and uses the tool's interactive provisioning flow to set up access. [Red Hat EC2 deployment options](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_image_mode_for_rhel_to_build_deploy_and_manage_operating_systems/deploying-the-rhel-bootc-images)

## 3. Bring up WireGuard

Connect over the temporary TCP 22 rule as `poc-admin`. Generate a WireGuard key pair locally on each of the three machines: the bastion, runner, and operator workstation. Run the following once on each machine from a private directory and exchange the public keys. [WireGuard quick start](https://www.wireguard.com/quickstart/)

```bash
umask 077
wg genkey | tee wireguard.key | wg pubkey > wireguard.pub
```

On the bastion, create `/etc/wireguard/wg0.conf` as root with mode `0600`. Use the bastion's private key and the public keys from the other two machines.

```ini
[Interface]
Address = 10.77.0.1/24
ListenPort = 51820
PrivateKey = BASTION_WG_PRIVATE_KEY

[Peer]
PublicKey = RUNNER_WG_PUBLIC_KEY
AllowedIPs = 10.77.0.2/32

[Peer]
PublicKey = OPERATOR_WG_PUBLIC_KEY
AllowedIPs = 10.77.0.3/32
```

On the bastion, use `firewall-cmd --get-active-zones` to find the EC2 interface's zone, or `firewall-cmd --get-default-zone` if the interface has no explicit zone. Substitute it for `public` below if needed. The `wg-ssh` zone permits SSH on the decrypted WireGuard interface.

```bash
wan_zone=public
sudo firewall-cmd --permanent --zone="$wan_zone" --add-port=51820/udp
sudo firewall-cmd --permanent --new-zone=wg-ssh
sudo firewall-cmd --permanent --zone=wg-ssh --add-interface=wg0
sudo firewall-cmd --permanent --zone=wg-ssh --add-service=ssh
sudo firewall-cmd --reload
sudo systemctl enable --now wg-quick@wg0.service
sudo firewall-cmd --get-zone-of-interface=wg0
sudo wg show wg0
```

On the runner, create `/etc/wireguard/wg0.conf` with mode `0600` and bring it up with `sudo wg-quick up wg0`. On the operator workstation, use the same template with address `10.77.0.3/32` and the operator's own private key. Each client routes only the bastion's tunnel IP through WireGuard.

```ini
[Interface]
Address = 10.77.0.2/32
PrivateKey = RUNNER_WG_PRIVATE_KEY

[Peer]
PublicKey = BASTION_WG_PUBLIC_KEY
Endpoint = BASTION_ELASTIC_IP:51820
AllowedIPs = 10.77.0.1/32
PersistentKeepalive = 25
```

## 4. Restrict the SSH jump account

On the bastion, create an unprivileged account and install the runner's separate **jump SSH public key**. Copy the public key to the bastion first as `runner-jump.pub`.

```bash
sudo useradd --create-home --shell /usr/sbin/nologin ansible-jump
sudo install -d -m 0700 -o ansible-jump -g ansible-jump \
  /home/ansible-jump/.ssh
sudo install -m 0600 -o ansible-jump -g ansible-jump runner-jump.pub \
  /home/ansible-jump/.ssh/authorized_keys
sudo restorecon -RF /home/ansible-jump/.ssh
```

Add `/etc/ssh/sshd_config.d/01-jump.conf`. Keep the initial admin session open while testing. `MaxSessions 0` blocks shell, command, and subsystem sessions for the jump account while permitting forwarding. `PermitOpen` matches the destination string requested by the client, so use the same IPs in the Ansible inventory. [OpenSSH server configuration](https://man.openbsd.org/sshd_config.5)

```sshconfig
AllowUsers poc-admin ansible-jump@10.77.0.2
AllowTcpForwarding no
AllowStreamLocalForwarding no

Match User ansible-jump
    AuthenticationMethods publickey
    AllowTcpForwarding local
    PermitOpen 10.20.10.11:22 10.20.10.12:22
    PermitTTY no
    MaxSessions 0
```

```bash
sudo sshd -T -C user=ansible-jump,host=runner,addr=10.77.0.2 |
  grep -Ei '^(allowusers|allowtcpforwarding|permitopen|maxsessions) '
sudo sshd -t && sudo systemctl reload sshd
```

Verify a fresh operator SSH login to `poc-admin@10.77.0.1` with the operator tunnel up. Then remove the temporary TCP 22 ingress rule from the bastion security group and remove the host firewall's bootstrap SSH allowance from the EC2 interface's zone. For the default service-based rule, run `sudo firewall-cmd --permanent --zone="$wan_zone" --remove-service=ssh` followed by `sudo firewall-cmd --reload`. Review the zone for any separate TCP 22 rules.

## 5. Run Ansible through the tunnel

On the machine or execution environment that runs the Ansible job, make the tunnel and both SSH identities available. Populate its `known_hosts` from verified host keys for `10.77.0.1` and the private targets. Add the following to the runner's `~/.ssh/config`. [Ansible SSH connection plugin](https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/ssh_connection.html)

```sshconfig
Host bastion-wg
    HostName 10.77.0.1
    User ansible-jump
    IdentityFile ~/.ssh/bastion_jump
    IdentitiesOnly yes
    StrictHostKeyChecking yes

Host 10.20.10.11 10.20.10.12
    IdentityFile ~/.ssh/ansible_target
    IdentitiesOnly yes
    StrictHostKeyChecking yes
```

Save the following as `inventory.yml`, adjusting the target SSH user as needed.

```yaml
all:
  children:
    private:
      vars:
        ansible_connection: ssh
        ansible_user: ec2-user
        ansible_ssh_common_args: '-o ProxyJump=bastion-wg'
      hosts:
        app01:
          ansible_host: 10.20.10.11
        app02:
          ansible_host: 10.20.10.12
```

```bash
ssh -J bastion-wg ec2-user@10.20.10.11 true
ansible -i inventory.yml private -m ansible.builtin.ping
```

Confirm that a shell session on `bastion-wg` and a forwarding request for an address outside `PermitOpen` are both denied. From outside the tunnel, check that TCP 22 on the Elastic IP is unreachable. After an authorized reboot, confirm the WireGuard handshake and rerun the Ansible ping. For image updates, rebuild and push a new tag, then use `bootc switch` on the bastion with registry pull access. Instance-specific SSH and WireGuard configuration lives under `/etc`. [Red Hat bootc image management](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_image_mode_for_rhel_to_build_deploy_and_manage_operating_systems/managing-rhel-bootc-images)
