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

### Register a private AMI with S3 staging

Keep the Quay repository private. The builder uploads a temporary disk file to a private S3 bucket, imports it as an EBS snapshot, and registers an account-private AMI in EC2. The AMI appears under **EC2 → AMIs → Owned by me** in the selected Region. The builder removes the staging object after import. Use an existing bucket owned by the target AWS account in that Region. Check the RHEL minor release against the VM Import/Export support table. [Red Hat AMI build instructions](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_image_mode_for_rhel_to_build_deploy_and_manage_operating_systems/creating-bootc-compatible-base-disk-images-by-using-bootc-image-builder), [AWS import requirements](https://docs.aws.amazon.com/vm-import/latest/userguide/prerequisites.html)

Set up two AWS identities before running the builder:

- **Build caller.** Use credentials for an IAM user or assumed role in the target account. Grant `iam:PassRole` on that account's `vmimport` role. The builder needs `ec2:DescribeRegions`, `ec2:ImportSnapshot`, `ec2:DescribeImportSnapshotTasks`, `ec2:RegisterImage`, and `ec2:CreateTags`. The verification commands below also use `ec2:DescribeImages` and `ec2:DescribeImageAttribute`. [AWS caller permissions](https://docs.aws.amazon.com/vm-import/latest/userguide/required-permissions.html), [Uploader registration calls](https://github.com/osbuild/image-builder/blob/v0.251.0/pkg/cloud/awscloud/awscloud.go)
- **Staging access for the build caller.** Grant `s3:ListAllMyBuckets` on `*`, `s3:GetBucketAcl` and `s3:GetBucketLocation` on the staging bucket ARN, and `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`, and `s3:AbortMultipartUpload` on its object ARN pattern. The uploader lists and checks the bucket before uploading and uses delete permission for cleanup. [Uploader preflight and cleanup](https://github.com/osbuild/image-builder/blob/v0.251.0/pkg/cloud/awscloud/uploader.go), [S3 API permissions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html)
- **VM Import/Export service role.** Create `vmimport` using the AWS service-role instructions. Its trust policy allows `vmie.amazonaws.com` to assume it with external ID `vmimport`. Give it read and list access to the staging bucket and the EC2 permissions in the AWS role policy. If the bucket or snapshots use a customer-managed KMS key, configure the applicable KMS permissions and key policy for the caller and role. [AWS service role setup](https://docs.aws.amazon.com/vm-import/latest/userguide/required-permissions.html#vmimport-role), [AWS KMS import troubleshooting](https://docs.aws.amazon.com/vm-import/latest/userguide/vmimport-troubleshooting.html)

To supply credentials from YAML, fill in these quoted values locally in `credentials.yml` and set its permissions with `chmod 600 credentials.yml`. Include the session token for temporary credentials. The YAML workflow uses Python 3 with PyYAML (`python3-pyyaml` on RHEL). Git and Podman's build context both exclude the credential file. [AWS credential environment variables](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-envvars.html), [Podman build context](https://docs.podman.io/en/stable/markdown/podman-build.1.html)

```yaml
aws_access_key_id: ""
aws_secret_access_key: ""
aws_session_token: ""
```

Set the Region, bucket, and a unique AMI name. The example loads `credentials.yml`. To use an AWS CLI v2 profile instead, set `aws_credentials_file=` and set `aws_profile` to your profile name. If it uses IAM Identity Center, sign in with `aws sso login --profile "$aws_profile"` before running the identity check. Verify the caller is in the target account and the bucket location matches `aws_region`. The bucket location can appear as `None` for `us-east-1` or `EU` for `eu-west-1`. [AWS CLI profiles](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html), [S3 bucket location values](https://docs.aws.amazon.com/cli/latest/reference/s3api/get-bucket-location.html)

```bash
aws_credentials_file=credentials.yml
aws_profile=YOUR_AWS_PROFILE
aws_region=YOUR_AWS_REGION
aws_bucket=YOUR_PRIVATE_IMPORT_BUCKET
ami_name=rhel10-wireguard-bastion-v1

aws_cli() {
  if [ -n "$aws_credentials_file" ]; then
    python3 scripts/aws-with-credentials.py "$aws_credentials_file" "$@"
  else
    aws --profile "$aws_profile" "$@"
  fi
}

aws_cli sts get-caller-identity --region "$aws_region"
aws_cli s3api get-bucket-location --region "$aws_region" \
  --bucket "$aws_bucket" --query LocationConstraint --output text
```

Pull the Quay image into rootful Podman storage for the privileged AMI builder. Use the same shell as the identity check so the builder can export the selected credentials into a temporary environment file. The example removes that file when the builder exits. Use a session that will stay valid through the build and import. [AWS CLI credential export](https://docs.aws.amazon.com/cli/latest/reference/configure/export-credentials.html), [Builder credential options](https://github.com/osbuild/bootc-image-builder#aws-credentials-via-environment)

```bash
(
  set -e
  sudo podman pull --authfile "$authfile" "$image"

  aws_env_file=$(mktemp)
  trap 'rm -f -- "$aws_env_file"' EXIT
  aws_cli configure export-credentials --format env-no-export > "$aws_env_file"

  sudo podman run --authfile "$authfile" --rm --privileged \
    --security-opt label=type:unconfined_t \
    -v /var/lib/containers/storage:/var/lib/containers/storage \
    --env-file "$aws_env_file" \
    registry.redhat.io/rhel10/bootc-image-builder:latest \
    --type ami \
    --aws-ami-name "$ami_name" \
    --aws-bucket "$aws_bucket" \
    --aws-region "$aws_region" \
    "$image"
)
```

Use the AMI ID reported by the builder. Verify the image is `available`, `Public` is `false`, and `LaunchPermissions` is empty for an owner-only AMI. [EC2 AMI launch permissions](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/sharingamis-intro.html)

```bash
ami_id=ami-REPLACE_WITH_REGISTERED_ID
aws_cli ec2 wait image-available --region "$aws_region" \
  --image-ids "$ami_id"
aws_cli ec2 describe-images --region "$aws_region" \
  --image-ids "$ami_id" --owners self \
  --query 'Images[].{ID:ImageId,State:State,Public:Public}'
aws_cli ec2 describe-image-attribute --region "$aws_region" \
  --image-id "$ami_id" --attribute launchPermission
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

### Register a private AMI without an S3 staging bucket

Use a fresh EBS-backed RHEL EC2 instance as the source. Follow Red Hat's `system-reinstall-bootc` procedure to install the image from Quay onto that instance and verify it boots. Before capture, remove the credentials used for the Quay pull and prepare the instance for cloning, including resetting cloud-init state and SSH host keys for first boot. Generate WireGuard keys and configure peers on each launched bastion. In EC2, select **Actions → Image and templates → Create image**, or call `aws ec2 create-image` with an identity that has `ec2:CreateImage` permission. EC2 creates the backing EBS snapshots and registers the private AMI directly. This also provides an alternative when the disk import path rejects the RHEL version. [Red Hat EC2 installation procedure](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_image_mode_for_rhel_to_build_deploy_and_manage_operating_systems/deploying-the-rhel-bootc-images), [Create an EBS-backed AMI](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/creating-an-ami-ebs.html)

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
