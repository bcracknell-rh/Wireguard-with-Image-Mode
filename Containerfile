FROM registry.redhat.io/rhel10/rhel-bootc-aws:1797440440

RUN dnf -y install cloud-init firewalld openssh-server sudo wireguard-tools \
    && dnf clean all \
    && systemctl enable firewalld.service sshd.service

RUN install -d -m 0700 /etc/wireguard \
    && install -d -m 0755 /etc/ssh/sshd_config.d \
    && printf '%s\n' \
        'PermitRootLogin no' \
        'PasswordAuthentication no' \
        'KbdInteractiveAuthentication no' \
        'AllowAgentForwarding no' \
        'X11Forwarding no' \
        > /etc/ssh/sshd_config.d/00-bastion.conf \
    && bootc container lint
