#!/bin/bash
# Runs ON THE VPS. Points the chat's "Strategy research" preset (your default) at 9router's free DeepSeek model.
# Only that preset's endpoint/model change; its prompt and everything else stay. Prints before/after.
set -u
M="${CHAT_MODEL:-oc/deepseek-v4.1-flash-free}"
DB=$(docker exec chat-mongodb mongosh --quiet --eval 'db.getMongo().getDBNames().filter(n=>!["admin","local","config"].includes(n)).join(",")' 2>/dev/null)
echo "databases: $DB"
for d in ${DB//,/ }; do
  docker exec chat-mongodb mongosh --quiet "$d" --eval "
    const q={title:'Strategy research'};
    const n=db.presets.countDocuments(q);
    if(n){
      print('$d before: '+JSON.stringify(db.presets.find(q,{_id:0,endpoint:1,endpointType:1,model:1,defaultPreset:1}).toArray()));
      db.presets.updateMany(q,{\$set:{endpoint:'9router',endpointType:'custom',model:'$M',modelLabel:'Strategy research'}});
      print('$d after: '+JSON.stringify(db.presets.find(q,{_id:0,endpoint:1,endpointType:1,model:1,defaultPreset:1}).toArray()));
    }" 2>&1 | grep -v -i "warning"
done
echo DONE
