from __future__ import print_function
import os
import sys
from setuptools import setup
import pkg_resources
from packaging import version

# Runtime dependencies, one per line; BUILD.bazel reads the same file
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    dependencies = f.read().splitlines()

# sonic_dependencies, version requirement only supports '>='
sonic_dependencies = [d for d in dependencies if d.startswith('sonic-')]
for package in sonic_dependencies:
    try:
        package_dist = pkg_resources.get_distribution(package.split(">=")[0])
    except pkg_resources.DistributionNotFound:
        print(package + " is not found!", file=sys.stderr)
        print("Please build and install SONiC python wheels dependencies from sonic-buildimage", file=sys.stderr)
        exit(1)
    if ">=" in package:
        if version.parse(package_dist.version) >= version.parse(package.split(">=")[1]):
            continue
        print(package + " version not match!", file=sys.stderr)
        exit(1)

setup(
    name = 'sonic-host-services',
    version = '1.0',
    description = 'Python services which run in the SONiC host OS',
    license = 'Apache 2.0',
    author = 'SONiC Team',
    author_email = 'linuxnetdev@microsoft.com',
    url = 'https://github.com/Azure/sonic-buildimage',
    maintainer = 'Joe LeVeque',
    maintainer_email = 'jolevequ@microsoft.com',
    packages = [
        'host_modules',
        'utils'
    ],
    # Map packages to their actual dirs
    package_dir = {
        'host_modules': 'host_modules',
        'utils': 'utils'
    },
    scripts=[
        'scripts/caclmgrd',
        'scripts/hostcfgd',
        'scripts/featured',
        'scripts/aaastatsd',
        'scripts/procdockerstatsd',
        'scripts/determine-reboot-cause',
        'scripts/process-reboot-cause',
        'scripts/gnoi_shutdown_daemon.py',
        'scripts/switch_platform_init.py',
        'scripts/sonic-host-server',
        'scripts/ldap.py',
        'scripts/console-monitor'
    ],
    install_requires = dependencies,
    setup_requires = [
        'pytest-runner',
        'wheel'
    ],
    tests_require = [
        'parameterized',
        'pytest',
        'pyfakefs',
        'sonic-py-common',
        'deepdiff>=6.2.2',
        'psutil'
    ],
    extras_require = {
        "testing": [
            'parameterized',
            'pytest',
            'pyfakefs',
            'sonic-py-common',
            'deepdiff>=6.2.2'
        ]
    },
    classifiers = [
        'Development Status :: 3 - Alpha',
        'Environment :: Console',
        'Intended Audience :: Developers',
        'Intended Audience :: Information Technology',
        'Intended Audience :: System Administrators',
        'License :: OSI Approved :: Apache Software License',
        'Natural Language :: English',
        'Operating System :: POSIX :: Linux',
        'Programming Language :: Python :: 3.7',
        'Topic :: System',
    ],
    keywords = 'sonic SONiC host services',
    test_suite = 'setup.get_test_suite'
)
