#!/bin/bash
docker build -t lidar:2d -f /home/sleeper/docker_local/Dockerfile.carto /home/sleeper/docker_local > /tmp/build2.log 2>&1
echo BUILD2_EXIT=$? >> /tmp/build2.log
