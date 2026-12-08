#!/bin/bash
docker build -t lidar:jazzy -f /home/sleeper/docker_local/Dockerfile.lidar /home/sleeper/docker_local > /tmp/build.log 2>&1
echo BUILD_EXIT=$? >> /tmp/build.log
